"""Profiles, progress, the leaderboard and promotion reviews."""

import discord
from discord import app_commands
from discord.ext import commands

from .. import requirements, ui
from ..ranks import Tier
from .common import linked_row, require, service_of

PERIODS = {"week": ("in the last 7 days", 7), "month": ("in the last 30 days", 30), "all": ("all time", None)}


class Records(commands.Cog):
    @app_commands.command(description="Rank, service record and medals")
    async def profile(self, interaction: discord.Interaction, member: discord.Member | None = None) -> None:
        await interaction.response.defer(thinking=True)
        service = service_of(interaction)
        row = await linked_row(interaction, member)
        roblox_id = row["roblox_id"]
        await interaction.followup.send(
            view=ui.profile(
                row,
                await service.db.stats(roblox_id, since_rank=False),
                await service.db.hosted(roblox_id),
                await service.db.member_medals(roblox_id),
                await service.roblox.headshot(roblox_id),
            )
        )

    @app_commands.command(description="How close you are to your next rank")
    async def progress(self, interaction: discord.Interaction, member: discord.Member | None = None) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        service = service_of(interaction)
        row = await linked_row(interaction, member)
        stats = await service.db.stats(row["roblox_id"], since_rank=True)
        thumb = await service.roblox.headshot(row["roblox_id"])
        need = requirements.REQUIREMENTS.get(row["rank"])
        await interaction.followup.send(view=ui.progress(row, stats, need, thumb), ephemeral=True)

    @app_commands.command(description="Who has attended the most events")
    @app_commands.choices(
        period=[
            app_commands.Choice(name="Last 7 days", value="week"),
            app_commands.Choice(name="Last 30 days", value="month"),
            app_commands.Choice(name="All time", value="all"),
        ]
    )
    async def leaderboard(self, interaction: discord.Interaction, period: str = "month") -> None:
        label, days = PERIODS[period]
        rows = await service_of(interaction).db.leaderboard(days)
        await interaction.response.send_message(view=ui.leaderboard(rows, label))

    @app_commands.command(description="Promotions waiting for a decision")
    @require(Tier.HIGH_COMMAND)
    async def promotions(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        db = service_of(interaction).db
        rows = await db.pending_promotions()
        if not rows:
            text = "Nobody is waiting for a decision."
            if not requirements.ACTIVE:
                text += " Promotions stay off until the real requirements are set."
            await interaction.followup.send(view=ui.card("Promotions", text), ephemeral=True)
        for row in rows:
            stats = await db.stats(row["roblox_id"], since_rank=True)
            need = requirements.REQUIREMENTS[row["from_rank"]]
            await interaction.followup.send(view=ui.promotion(row, stats, need), ephemeral=True)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Records())
