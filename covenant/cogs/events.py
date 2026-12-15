"""Logging events from Discord. The Rally Bay logs them through web.py."""

import re

import discord
from discord import app_commands
from discord import ui as dui
from discord.ext import commands

from .. import ui
from ..ranks import Tier
from ..requirements import EVENT_TYPES, RESULTS
from ..service import ServiceError
from .common import linked_row, require, service_of

TYPE_CHOICES = [app_commands.Choice(name=label, value=key) for key, label in EVENT_TYPES.items()]
RESULT_CHOICES = [app_commands.Choice(name=label, value=key) for key, label in RESULTS.items()]


class LogEventModal(dui.Modal):
    attendees = dui.Label(
        text="Who attended?",
        description="Verified members, up to 25. You and your co-host are added for you.",
        component=dui.UserSelect(placeholder="Choose members", max_values=25, required=False),
    )
    extra = dui.Label(
        text="Anyone else?",
        description="Roblox usernames, for people who aren't verified or don't fit above.",
        component=dui.TextInput(
            style=discord.TextStyle.paragraph,
            placeholder="Username1, Username2",
            required=False,
            max_length=2000,
        ),
    )
    notes = dui.Label(
        text="Notes",
        component=dui.TextInput(style=discord.TextStyle.paragraph, required=False, max_length=500),
    )

    def __init__(self, type: str, result: str | None, cohost: discord.Member | None) -> None:
        super().__init__(title=f"Log a {EVENT_TYPES[type]}", timeout=900)
        self.type, self.result, self.cohost = type, result, cohost

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        service = service_of(interaction)
        # The form can sit open for a while, so check again.
        if await service.tier(interaction.user) < Tier.OFFICER:
            raise ServiceError("Only Officer and above can use this.")
        host = await linked_row(interaction, None)
        cohost = await linked_row(interaction, self.cohost) if self.cohost else None

        chosen = [u for u in self.attendees.component.values if not u.bot]
        linked = await service.db.members_by_discord([u.id for u in chosen])
        skipped = [u.mention for u in chosen if u.id not in linked]

        names = list(dict.fromkeys(n for n in re.split(r"[\s,]+", self.extra.component.value) if n))
        if len(names) > 100:
            raise ServiceError("That's more than 100 usernames. Split it into two events.")
        found = await service.roblox.users_by_name(names)
        skipped += [f"`{n}`" for n in names if n.lower() not in found]

        event_id, _, count = await service.record_event(
            type=self.type,
            host_id=host["roblox_id"],
            cohost_id=cohost["roblox_id"] if cohost else None,
            attendees={r["roblox_id"] for r in linked.values()} | {u.id for u in found.values()},
            result=self.result,
            notes=self.notes.component.value.strip() or None,
            source="discord",
            request_id=f"discord-{interaction.id}",
        )
        text = f"Event **#{event_id}** saved with {count} in attendance."
        if skipped:
            text += (
                f"\n\n**Not counted**\n{', '.join(skipped)}\n"
                "They aren't verified, or the username is wrong."
            )
        await interaction.followup.send(view=ui.ok("Event logged", text), ephemeral=True)

    async def on_error(self, interaction: discord.Interaction, error: Exception) -> None:
        await interaction.client.tree.on_error(interaction, error)


class Events(commands.Cog):
    event = app_commands.Group(name="event", description="Log and manage events", guild_only=True)

    @event.command(name="log", description="Log an event you hosted")
    @app_commands.describe(type="What kind of event", result="How it ended", cohost="Who hosted it with you")
    @app_commands.choices(type=TYPE_CHOICES, result=RESULT_CHOICES)
    @require(Tier.OFFICER)
    async def log(
        self,
        interaction: discord.Interaction,
        type: str,
        result: str | None = None,
        cohost: discord.Member | None = None,
    ) -> None:
        await linked_row(interaction, None)
        if cohost:
            await linked_row(interaction, cohost)
        await interaction.response.send_modal(LogEventModal(type, result, cohost))

    @event.command(name="recent", description="The last 10 events")
    async def recent(self, interaction: discord.Interaction) -> None:
        rows = await service_of(interaction).db.recent_events()
        await interaction.response.send_message(view=ui.recent_events(rows), ephemeral=True)

    @event.command(name="view", description="Show one event in full")
    async def view(self, interaction: discord.Interaction, number: app_commands.Range[int, 1, 2**31 - 1]) -> None:
        db = service_of(interaction).db
        row = await db.event(number)
        if row is None:
            raise ServiceError(f"There's no event #{number}.")
        await interaction.response.send_message(
            view=ui.event(row, await db.event_attendees(number)), ephemeral=True
        )

    @event.command(name="void", description="Stop an event counting, if it was logged by mistake")
    @require(Tier.HIGH_COMMAND)
    async def void(self, interaction: discord.Interaction, number: app_commands.Range[int, 1, 2**31 - 1]) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        await service_of(interaction).void_event(number, interaction.user.id)
        await interaction.followup.send(
            view=ui.ok("Event voided", f"Event #{number} no longer counts for anyone."), ephemeral=True
        )


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Events())
