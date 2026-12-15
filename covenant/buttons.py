"""Buttons that keep working after a restart, because everything they need is in their id."""

import re

import discord
from discord import ui as dui

from . import ui
from .db import CODE_LIFETIME
from .ranks import Tier
from .requirements import REQUIREMENTS, Requirement
from .service import ServiceError


async def send_code(interaction: discord.Interaction) -> None:
    """The private 'here is your code' reply, used by /verify and the panel's button."""
    await interaction.response.defer(ephemeral=True, thinking=True)
    bot = interaction.client
    code = await bot.service.db.create_code(
        interaction.user.id, str(interaction.user), interaction.channel_id
    )
    expires = ui.when(discord.utils.utcnow() + CODE_LIFETIME)
    await interaction.followup.send(
        view=ui.verify_code(code, expires, bot.config.verify_game_url), ephemeral=True
    )


class VerifyButton(dui.DynamicItem[dui.Button], template=r"covenant:verify"):
    def __init__(self) -> None:
        super().__init__(
            dui.Button(label="Verify", style=discord.ButtonStyle.primary, custom_id="covenant:verify")
        )

    @classmethod
    async def from_custom_id(cls, interaction, item, match: re.Match[str]):
        return cls()

    async def callback(self, interaction: discord.Interaction) -> None:
        await send_code(interaction)


class PromotionButton(
    dui.DynamicItem[dui.Button], template=r"covenant:promotion:(?P<action>approve|deny):(?P<id>\d+)"
):
    def __init__(self, action: str, promotion_id: int) -> None:
        approve = action == "approve"
        super().__init__(
            dui.Button(
                label="Approve" if approve else "Deny",
                style=discord.ButtonStyle.success if approve else discord.ButtonStyle.danger,
                custom_id=f"covenant:promotion:{action}:{promotion_id}",
            )
        )
        self.approve = approve
        self.promotion_id = promotion_id

    @classmethod
    async def from_custom_id(cls, interaction, item, match: re.Match[str]):
        return cls(match["action"], int(match["id"]))

    async def callback(self, interaction: discord.Interaction) -> None:
        service = interaction.client.service
        if await service.tier(interaction.user) < Tier.HIGH_COMMAND:
            await interaction.response.send_message(
                view=ui.error("Only High Command can review promotions."), ephemeral=True
            )
            return
        await interaction.response.defer()
        try:
            outcome = await service.review_promotion(self.promotion_id, self.approve, interaction.user.id)
        except ServiceError as error:
            await interaction.followup.send(view=ui.error(str(error)), ephemeral=True)
            return
        row = await service.db.promotion(self.promotion_id)
        stats = await service.db.stats(row["roblox_id"], since_rank=True)
        need = REQUIREMENTS.get(row["from_rank"], Requirement())
        await interaction.edit_original_response(view=ui.promotion(row, stats, need, outcome))


async def review_check(
    interaction: discord.Interaction, check_id: int, approve: bool, reason: str | None = None
) -> None:
    await interaction.response.defer(ephemeral=True, thinking=True)
    try:
        view = await interaction.client.service.review_check(check_id, approve, interaction.user, reason)
    except ServiceError as error:
        view = ui.error(str(error))
    await interaction.followup.send(view=view, ephemeral=True)


class DenyCheckModal(dui.Modal, title="Deny background check"):
    reason = dui.Label(
        text="Reason",
        description="Shown on the card for the Inquisition. The member isn't messaged.",
        component=dui.TextInput(style=discord.TextStyle.paragraph, required=False, max_length=500),
    )

    def __init__(self, check_id: int) -> None:
        super().__init__(timeout=900)
        self.check_id = check_id

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await review_check(interaction, self.check_id, False, self.reason.component.value.strip() or None)


class CheckButton(
    dui.DynamicItem[dui.Button], template=r"covenant:check:(?P<action>approve|deny):(?P<id>\d+)"
):
    def __init__(self, action: str, check_id: int) -> None:
        approve = action == "approve"
        super().__init__(
            dui.Button(
                label="Approve" if approve else "Deny",
                style=discord.ButtonStyle.success if approve else discord.ButtonStyle.danger,
                custom_id=f"covenant:check:{action}:{check_id}",
            )
        )
        self.approve = approve
        self.check_id = check_id

    @classmethod
    async def from_custom_id(cls, interaction, item, match: re.Match[str]):
        return cls(match["action"], int(match["id"]))

    async def callback(self, interaction: discord.Interaction) -> None:
        if self.approve:
            await review_check(interaction, self.check_id, True)
        elif await interaction.client.service.may_review_checks(interaction.user):
            await interaction.response.send_modal(DenyCheckModal(self.check_id))
        else:
            await interaction.response.send_message(
                view=ui.error("Only the Inquisition and High Command can do this."), ephemeral=True
            )


DYNAMIC_ITEMS = (VerifyButton, PromotionButton, CheckButton)
