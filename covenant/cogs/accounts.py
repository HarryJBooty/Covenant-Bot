"""Verification and linked accounts."""

import discord
from discord import app_commands
from discord.ext import commands

from .. import ui
from ..buttons import send_code
from ..ranks import Tier
from ..service import ServiceError
from .common import linked_row, require, service_of


class Accounts(commands.Cog):
    @app_commands.command(description="Link your Roblox account, or switch to a different one")
    async def verify(self, interaction: discord.Interaction) -> None:
        await send_code(interaction)

    @app_commands.command(description="Refresh roles and nickname from Roblox")
    @app_commands.describe(member="Officers only: refresh someone else")
    async def update(self, interaction: discord.Interaction, member: discord.Member | None = None) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        service = service_of(interaction)
        target = member or interaction.user
        if target.id != interaction.user.id and await service.tier(interaction.user) < Tier.OFFICER:
            raise ServiceError("Only officers can update other people.")
        report = await service.sync(target.id)
        await interaction.followup.send(view=ui.synced("Updated", report), ephemeral=True)

    @app_commands.command(description="Show the Roblox account linked to a member, or the other way round")
    @app_commands.describe(member="Look up a Discord member", roblox="Or look up a Roblox username")
    @require(Tier.OFFICER)
    async def whois(
        self,
        interaction: discord.Interaction,
        member: discord.Member | None = None,
        roblox: str | None = None,
    ) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        service = service_of(interaction)
        if roblox:
            user = (await service.roblox.users_by_name([roblox.strip()])).get(roblox.strip().lower())
            row = await service.db.member(user.id) if user else None
            if row is None:
                raise ServiceError("I have no record of that Roblox account.")
        else:
            row = await linked_row(interaction, member)
        thumb = await service.roblox.headshot(row["roblox_id"])
        await interaction.followup.send(view=ui.whois(row, thumb), ephemeral=True)

    @app_commands.command(description="Link a member by hand when they can't verify themselves")
    @require(Tier.HIGH_COMMAND)
    async def forcelink(self, interaction: discord.Interaction, member: discord.Member, roblox: str) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        service = service_of(interaction)
        if member.bot:
            raise ServiceError("Bots can't be linked.")
        user = (await service.roblox.users_by_name([roblox.strip()])).get(roblox.strip().lower())
        if user is None:
            raise ServiceError("There's no Roblox account with that name.")
        # Linking hands out the Roblox account's permissions, so nobody can hand out more than they have.
        tier = await service.tier(interaction.user)
        if tier < Tier.LEAD_COMMAND:
            actor = await linked_row(interaction, None)
            rank = (await service.roblox.membership(user.id)).rank
            if rank >= (actor["rank"] or 0):
                raise ServiceError("You can only link accounts ranked below you. Ask Lead Command.")
        report = await service.link(member.id, user.id, user.name, "staff", interaction.user.id)
        view = (
            ui.synced("Linked", report)
            if report
            else ui.ok("Linked", "Roblox isn't responding, so their roles will follow within a few minutes.")
        )
        await interaction.followup.send(view=view, ephemeral=True)

    @app_commands.command(description="Remove a member's link and their rank roles")
    @require(Tier.HIGH_COMMAND)
    async def unlink(self, interaction: discord.Interaction, member: discord.Member) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        service = service_of(interaction)
        row = await linked_row(interaction, member)
        await service.db.unlink(member.id)
        await service.clear_roles(member.id)
        await service.audit(
            interaction.user.id, "Account unlinked", f"{member.mention} was **{ui.esc(row['username'])}**"
        )
        await interaction.followup.send(
            view=ui.ok("Unlinked", f"{member.mention} is no longer linked. Their event history is kept."),
            ephemeral=True,
        )


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Accounts())
