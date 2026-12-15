"""Helpers shared by the command modules."""

import discord
from discord import app_commands

from ..ranks import Tier
from ..service import Service, ServiceError


def service_of(interaction: discord.Interaction) -> Service:
    return interaction.client.service


def require(tier: Tier):
    """Limit a command to a tier. Enforced by the bot, whatever Discord's own settings say."""

    async def check(interaction: discord.Interaction) -> bool:
        if not isinstance(interaction.user, discord.Member):
            raise app_commands.CheckFailure("Use this in the Covenant server.")
        if await service_of(interaction).tier(interaction.user) < tier:
            raise app_commands.CheckFailure(f"Only {tier.label} and above can use this.")
        return True

    return app_commands.check(check)


async def linked_row(interaction: discord.Interaction, member: discord.Member | None):
    """The database row for a member, or for whoever ran the command."""
    target = member or interaction.user
    row = await service_of(interaction).db.member_by_discord(target.id)
    if row is None:
        raise ServiceError(
            "You haven't verified yet. Use `/verify` first."
            if target.id == interaction.user.id
            else f"{target.mention} hasn't verified yet."
        )
    return row
