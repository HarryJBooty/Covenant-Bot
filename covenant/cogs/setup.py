"""Server setup. Lead Command and Discord administrators only."""

import io

import discord
from discord import app_commands
from discord import ui as dui
from discord.ext import commands

from .. import ui
from ..buttons import VerifyButton
from ..importer import ImportPlan, report
from ..ranks import DIVISIONS, GROUP_ROLES, RANKS, Tier, guess_group_roles
from ..service import CHANNELS, ServiceError
from .common import require, service_of

DANGEROUS = discord.Permissions(
    administrator=True, manage_guild=True, manage_roles=True, ban_members=True, kick_members=True
)


class ImportButton(dui.Button):
    def __init__(self, plan: ImportPlan) -> None:
        count = len(plan.matches)
        super().__init__(
            label=f"Link {count} member{'' if count == 1 else 's'}", style=discord.ButtonStyle.success
        )
        self.plan = plan

    async def callback(self, interaction: discord.Interaction) -> None:
        service = service_of(interaction)
        if await service.tier(interaction.user) < Tier.LEAD_COMMAND:
            await interaction.response.send_message(
                view=ui.error("Only Lead Command can do this."), ephemeral=True
            )
            return
        self.view.stop()
        await interaction.response.edit_message(
            view=ui.card(
                "Importing",
                f"Linking {len(self.plan.matches)} members. This can take several minutes.",
                "The result will be posted here, and in the staff log if you've set one.",
                colour=ui.PLASMA,
            )
        )
        try:
            linked, skipped, waiting = await service.run_import(self.plan.matches, interaction.user.id)
            text = f"**{linked}** linked, **{skipped}** skipped."
            if waiting:
                text += f"\n{waiting} will get their roles within the next 10 to 20 minutes."
            view = ui.ok("Import finished", text)
        except ServiceError as error:
            view = ui.error(str(error))
        try:
            await interaction.followup.send(view=view, ephemeral=True)
        except discord.HTTPException:
            pass  # a long import can outlive the interaction; the staff log has the result


def check_role(interaction: discord.Interaction, role: discord.Role) -> None:
    """Raise unless the bot can give this role out and the person may choose it."""
    if role.is_default() or role.managed:
        raise ServiceError(f"{role.mention} can't be given to people.")
    if role >= interaction.guild.me.top_role:
        raise ServiceError(f"Move my role above {role.mention} first.")
    # Otherwise the bot could be used to hand out a role the person could not give themselves.
    user = interaction.user
    if user.id != interaction.guild.owner_id and role >= user.top_role:
        raise ServiceError("You can only choose roles below your own highest role.")


class GroupRoleSelect(dui.RoleSelect):
    def __init__(self, role: discord.Role | None) -> None:
        super().__init__(
            placeholder="Choose a role", min_values=0, max_values=1, default_values=[role] if role else []
        )
        self.chosen = role

    async def callback(self, interaction: discord.Interaction) -> None:
        self.chosen = self.values[0] if self.values else None
        await interaction.response.defer()


class GroupRolesView(dui.LayoutView):
    """The five shared roles, filled in with what's saved or the best guess."""

    def __init__(self, current: dict[int, discord.Role]) -> None:
        super().__init__(timeout=600)
        self.selects = {number: GroupRoleSelect(current.get(number)) for number in GROUP_ROLES}
        box = dui.Container(accent_colour=ui.PLASMA)
        box.add_item(
            dui.TextDisplay(
                "## Shared roles\nCheck each role is the right one, change any that aren't, then press Save. "
                "Nothing is given out until you do."
            )
        )
        for number, select in self.selects.items():
            group = GROUP_ROLES[number]
            box.add_item(dui.TextDisplay(f"**{group.name}** · {group.who}"))
            box.add_item(dui.ActionRow(select))
        save = dui.Button(label="Save", style=discord.ButtonStyle.success)
        save.callback = self.save
        box.add_item(dui.ActionRow(save))
        box.add_item(
            dui.TextDisplay(
                "-# Linked members below a role's rank will lose it, even if it was given by hand. "
                "Anything left empty is ignored."
            )
        )
        self.add_item(box)

    async def save(self, interaction: discord.Interaction) -> None:
        service = service_of(interaction)
        chosen = {number: s.chosen for number, s in self.selects.items() if s.chosen}
        try:
            if await service.tier(interaction.user) < Tier.LEAD_COMMAND:
                raise ServiceError("Only Lead Command can do this.")
            if len({r.id for r in chosen.values()}) < len(chosen):
                raise ServiceError("You've picked the same role twice.")
            roles = service.role_map(interaction.guild)
            taken = {r.id for r in (*roles.ranks.values(), *roles.divisions.values())}
            for role in chosen.values():
                check_role(interaction, role)
                if role.id in taken:
                    raise ServiceError(f"{role.mention} is already a rank or division role.")
        except ServiceError as error:
            await interaction.response.send_message(view=ui.error(str(error)), ephemeral=True)
            return
        self.stop()
        await service.set_setting("group_roles", {str(n): r.id for n, r in chosen.items()})
        lines = [f"{r.mention} for {GROUP_ROLES[n].who}" for n, r in chosen.items()]
        staff = [r.mention for r in chosen.values() if r.permissions.value & DANGEROUS.value]
        await interaction.response.edit_message(
            view=ui.card(
                "Shared roles saved",
                ui.bullets(lines) or "None are set.",
                "⚠️ These have staff permissions: " + ", ".join(staff) if staff else None,
                "Everyone linked will be updated within about 10 minutes." if chosen else None,
                colour=ui.GREEN,
            )
        )
        await service.audit(interaction.user.id, "Shared roles chosen", ui.bullets(lines) or "None")


class Setup(commands.Cog):
    setup = app_commands.Group(
        name="setup",
        description="Set up the bot",
        guild_only=True,
        default_permissions=discord.Permissions(manage_guild=True),
    )

    @setup.command(name="status", description="What's set up and what still needs doing")
    @require(Tier.LEAD_COMMAND)
    async def status(self, interaction: discord.Interaction) -> None:
        service, guild, config = service_of(interaction), interaction.guild, interaction.client.config
        roles = service.role_map(guild)
        mine = guild.me.guild_permissions
        problems = [
            f"I need the **{label}** permission"
            for label, has in (("Manage Roles", mine.manage_roles), ("Manage Nicknames", mine.manage_nicknames))
            if not has
        ]
        mapped = [*roles.ranks.values(), *roles.divisions.values(), *roles.groups.values()]
        problems += [f"Move my role above **{ui.esc(r.name)}**" for r in mapped if r >= guild.me.top_role]
        problems += [f"No role found for **{ui.esc(name)}**" for name in roles.missing]
        if unset := [g.name for n, g in GROUP_ROLES.items() if n not in roles.groups]:
            problems.append(f"Use `/setup shared-roles` to choose: {', '.join(unset)}")
        problems += [
            f"No channel set for **{label}**" for kind, label in CHANNELS.items() if not service.channel(kind)
        ]
        if inquisition := service.channel("inquisition"):
            allowed = inquisition.permissions_for(guild.me)
            role = service.inquisition_role()
            if not (allowed.view_channel and allowed.send_messages):
                problems.append(f"I can't post background checks in {inquisition.mention}")
            elif role and not role.mentionable and not allowed.mention_everyone:
                problems.append(
                    f"I can't ping {role.mention} in {inquisition.mention}. Let anyone mention that role, or "
                    "give me **Mention All Roles** there"
                )
        if not config.game_api_key:
            problems.append("`GAME_API_KEY` isn't set, so the games can't connect")
        if not config.verify_game_url:
            problems.append("`VERIFY_GAME_URL` isn't set")
        shown = problems[:25]
        if len(problems) > 25:
            shown.append(f"and {len(problems) - 25} more")
        await interaction.response.send_message(
            view=ui.card(
                "Setup",
                f"**Rank roles** {len(roles.ranks)}/{len(RANKS)}\n"
                f"**Division roles** {len(roles.divisions)}/{len(DIVISIONS)}\n"
                f"**Shared roles** {len(roles.groups)}/{len(GROUP_ROLES)}\n"
                f"**Automatic ranking** {'on' if service.ranker.enabled else 'off'}",
                "**To do**\n" + ui.bullets(shown) if shown else "Everything is set up.",
                colour=ui.AMBER if problems else ui.GREEN,
            ),
            ephemeral=True,
        )

    @setup.command(name="channel", description="Choose where the bot posts something")
    @app_commands.choices(
        kind=[app_commands.Choice(name=label, value=key) for key, label in CHANNELS.items()]
    )
    @require(Tier.LEAD_COMMAND)
    async def channel(
        self, interaction: discord.Interaction, kind: str, channel: discord.TextChannel
    ) -> None:
        allowed = channel.permissions_for(interaction.guild.me)
        if not (allowed.view_channel and allowed.send_messages):
            raise ServiceError(f"I can't post in {channel.mention}. Let me see it and send messages there.")
        await service_of(interaction).set_setting(f"channel_{kind}", channel.id)
        await interaction.response.send_message(
            view=ui.ok("Channel set", f"{CHANNELS[kind]} will go to {channel.mention}."), ephemeral=True
        )

    async def _choose_role(
        self, interaction: discord.Interaction, setting: str, key: int, label: str, role: discord.Role
    ) -> None:
        service = service_of(interaction)
        check_role(interaction, role)
        user = interaction.user
        await service.set_setting(setting, {**service.settings.get(setting, {}), str(key): role.id})
        text = f"**{label}** now gives {role.mention}."
        if role.permissions.value & DANGEROUS.value:
            text += "\n\n⚠️ That role has staff permissions, and everyone with this rank will get it."
        await service.audit(user.id, "Role chosen", f"**{label}** gives {role.mention}")
        await interaction.response.send_message(view=ui.ok("Role set", text), ephemeral=True)

    @setup.command(name="rank-role", description="Choose a rank's role, if its name didn't match by itself")
    @app_commands.choices(rank=[app_commands.Choice(name=r.name, value=n) for n, r in RANKS.items()])
    @require(Tier.LEAD_COMMAND)
    async def rank_role(self, interaction: discord.Interaction, rank: int, role: discord.Role) -> None:
        await self._choose_role(interaction, "rank_roles", rank, RANKS[rank].name, role)

    @setup.command(name="division-role", description="Choose a division's role")
    @app_commands.choices(
        # Sent as text: Discord limits whole numbers here less predictably than names.
        division=[app_commands.Choice(name=d.name, value=str(g)) for g, d in DIVISIONS.items()]
    )
    @require(Tier.LEAD_COMMAND)
    async def division_role(self, interaction: discord.Interaction, division: str, role: discord.Role) -> None:
        group_id = int(division)
        await self._choose_role(interaction, "division_roles", group_id, DIVISIONS[group_id].name, role)

    @setup.command(name="shared-roles", description="Choose the Covenant, NCO, Officer Corps and command roles")
    @require(Tier.LEAD_COMMAND)
    async def shared_roles(self, interaction: discord.Interaction) -> None:
        service, guild = service_of(interaction), interaction.guild
        roles = service.role_map(guild)
        current = dict(roles.groups)
        if "group_roles" not in service.settings:
            taken = {r.id for r in (*roles.ranks.values(), *roles.divisions.values())}
            names = {
                r.id: r.name
                for r in guild.roles
                if not r.is_default() and not r.managed and r.id not in taken
            }
            current = {n: guild.get_role(i) for n, i in guess_group_roles(names).items()}
        await interaction.response.send_message(view=GroupRolesView(current), ephemeral=True)

    @setup.command(name="import", description="Link existing members by name. Shows a preview first")
    @require(Tier.LEAD_COMMAND)
    async def import_(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        plan = await service_of(interaction).preview_import()
        view = ui.import_preview(plan, [ImportButton(plan)] if plan.matches else [])
        view.timeout = 600
        await interaction.followup.send(view=view, ephemeral=True)
        await interaction.followup.send(
            file=discord.File(io.BytesIO(report(plan).encode()), "import-preview.txt"), ephemeral=True
        )

    @setup.command(name="verify-panel", description="Post the verification panel in a channel")
    @require(Tier.LEAD_COMMAND)
    async def verify_panel(self, interaction: discord.Interaction, channel: discord.TextChannel) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            await channel.send(view=ui.verify_panel(VerifyButton()))
        except discord.Forbidden as error:
            raise ServiceError(f"I can't post in {channel.mention}.") from error
        await interaction.followup.send(
            view=ui.ok("Panel posted", f"It's in {channel.mention}."), ephemeral=True
        )


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Setup())
