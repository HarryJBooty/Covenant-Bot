"""Medals: High Command creates and awards them, everyone can see them."""

import discord
from discord import app_commands
from discord.ext import commands

from .. import ui
from ..ranks import Tier
from ..service import ServiceError
from .common import linked_row, require, service_of


async def medal_names(interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
    rows = await service_of(interaction).db.medals()
    return [
        app_commands.Choice(name=r["name"], value=r["name"])
        for r in rows
        if current.lower() in r["name"].lower()
    ][:25]


async def find_medal(interaction: discord.Interaction, name: str):
    medal = await service_of(interaction).db.medal(name)
    if medal is None:
        raise ServiceError("There's no medal with that name. See `/medal list`.")
    return medal


class Medals(commands.Cog):
    medal = app_commands.Group(name="medal", description="Medals", guild_only=True)

    @medal.command(name="list", description="Every medal and what it's for")
    async def list_(self, interaction: discord.Interaction) -> None:
        rows = await service_of(interaction).db.medals()
        await interaction.response.send_message(view=ui.medal_list(rows), ephemeral=True)

    @medal.command(description="Create a medal")
    @require(Tier.HIGH_COMMAND)
    async def create(
        self,
        interaction: discord.Interaction,
        name: app_commands.Range[str, 2, 50],
        description: app_commands.Range[str, 2, 150],
        emoji: app_commands.Range[str, 1, 60] = "🎖️",
    ) -> None:
        if not await service_of(interaction).db.create_medal(name, emoji, description):
            raise ServiceError("There's already a medal with that name.")
        await interaction.response.send_message(
            view=ui.ok(f"{emoji} {ui.esc(name)} created", "Give it out with `/medal award`."), ephemeral=True
        )

    @medal.command(description="Delete a medal and take it from everyone who has it")
    @app_commands.autocomplete(name=medal_names)
    @require(Tier.HIGH_COMMAND)
    async def delete(self, interaction: discord.Interaction, name: str) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        service = service_of(interaction)
        medal = await find_medal(interaction, name)
        await service.db.delete_medal(medal["id"])
        await service.audit(interaction.user.id, "Medal deleted", f"**{ui.esc(medal['name'])}**")
        await interaction.followup.send(view=ui.ok("Medal deleted"), ephemeral=True)

    @medal.command(description="Award a medal")
    @app_commands.autocomplete(name=medal_names)
    @require(Tier.HIGH_COMMAND)
    async def award(
        self,
        interaction: discord.Interaction,
        name: str,
        member: discord.Member,
        reason: app_commands.Range[str, 1, 300] | None = None,
    ) -> None:
        await interaction.response.defer(thinking=True)
        service = service_of(interaction)
        medal = await find_medal(interaction, name)
        row = await linked_row(interaction, member)
        if not await service.db.award_medal(medal["id"], row["roblox_id"], reason, interaction.user.id):
            raise ServiceError(f"{member.mention} already has that medal.")
        await service.audit(
            interaction.user.id, "Medal awarded", f"**{ui.esc(medal['name'])}** to {member.mention}"
        )
        await interaction.followup.send(
            view=ui.card(
                f"{medal['emoji']} {ui.esc(medal['name'])}",
                f"Awarded to {member.mention}",
                ui.esc(reason) if reason else ui.esc(medal["description"]),
                colour=ui.AMBER,
                thumb=await service.roblox.headshot(row["roblox_id"]),
            )
        )

    @medal.command(description="Take a medal back")
    @app_commands.autocomplete(name=medal_names)
    @require(Tier.HIGH_COMMAND)
    async def revoke(self, interaction: discord.Interaction, name: str, member: discord.Member) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        service = service_of(interaction)
        medal = await find_medal(interaction, name)
        row = await linked_row(interaction, member)
        if not await service.db.revoke_medal(medal["id"], row["roblox_id"]):
            raise ServiceError(f"{member.mention} doesn't have that medal.")
        await service.audit(
            interaction.user.id, "Medal revoked", f"**{ui.esc(medal['name'])}** from {member.mention}"
        )
        await interaction.followup.send(view=ui.ok("Medal revoked"), ephemeral=True)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Medals())
