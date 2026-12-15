"""Starts everything: database, web API and Discord bot, in one process."""

import asyncio
import logging

import aiohttp
import discord
from aiohttp import web
from discord import app_commands
from discord.ext import commands, tasks
from dotenv import load_dotenv

from . import ui
from .buttons import DYNAMIC_ITEMS
from .config import Config
from .db import Database
from .roblox import GroupRanker, RobloxClient, RobloxError
from .service import Service, ServiceError
from .web import create_app

log = logging.getLogger(__name__)

EXTENSIONS = ("accounts", "events", "records", "medals", "setup")


class CommandTree(app_commands.CommandTree):
    async def on_error(self, interaction: discord.Interaction, error: app_commands.AppCommandError) -> None:
        cause = getattr(error, "original", error)
        if isinstance(cause, ServiceError):
            text = str(cause)
        elif isinstance(cause, app_commands.CheckFailure):
            text = str(cause) or "You can't use that command."
        elif isinstance(cause, RobloxError):
            log.warning("Roblox unavailable: %s", cause)
            text = "Roblox isn't responding right now. Nothing was changed, so try again in a minute."
        else:
            log.error("Command failed", exc_info=cause)
            text = "Something went wrong on my side. It's been logged."
        try:
            if interaction.response.is_done():
                await interaction.followup.send(view=ui.error(text), ephemeral=True)
            else:
                await interaction.response.send_message(view=ui.error(text), ephemeral=True)
        except discord.HTTPException:
            log.warning("Could not report an error to the user")


class CovenantBot(commands.Bot):
    service: Service

    def __init__(self, config: Config):
        intents = discord.Intents.default()
        intents.members = True
        super().__init__(
            command_prefix=commands.when_mentioned,
            intents=intents,
            help_command=None,
            tree_cls=CommandTree,
            allowed_mentions=discord.AllowedMentions.none(),
            activity=discord.Activity(type=discord.ActivityType.watching, name="over the Covenant"),
        )
        self.config = config
        self._commands_synced = False

    def home(self) -> discord.Guild | None:
        """The one server this bot runs in."""
        if self.config.guild_id:
            return self.get_guild(self.config.guild_id)
        return self.guilds[0] if len(self.guilds) == 1 else None

    async def setup_hook(self) -> None:
        self.add_dynamic_items(*DYNAMIC_ITEMS)
        for name in EXTENSIONS:
            await self.load_extension(f"covenant.cogs.{name}")

    async def on_ready(self) -> None:
        guild = self.home()
        if guild is None:
            log.error("Set GUILD_ID: I'm in %d servers and don't know which to use", len(self.guilds))
            return
        if not self._commands_synced:
            self.tree.copy_global_to(guild=guild)
            await self.tree.sync(guild=guild)
            self._commands_synced = True
        missing = self.service.role_map(guild).missing
        log.info("Ready in %s. Roles not matched: %s", guild.name, ", ".join(missing) or "none")
        if not self.sync_loop.is_running():
            self.sync_loop.start()

    async def on_member_join(self, member: discord.Member) -> None:
        if member.bot or member.guild != self.home():
            return
        if await self.service.db.member_by_discord(member.id):
            try:
                await self.service.sync(member.id)
            except RobloxError as error:
                log.warning("Could not sync returning member: %s", error)

    @tasks.loop(minutes=10)
    async def sync_loop(self) -> None:
        try:
            synced, failed = await self.service.sync_all()
            log.info("Synced %d members, %d failed", synced, failed)
        except Exception:
            log.exception("Sync loop failed; trying again next time")


async def main() -> None:
    config = Config.from_env()
    db = await Database.connect(config.database_url)
    try:
        async with aiohttp.ClientSession() as session, CovenantBot(config) as bot:
            bot.service = Service(
                db,
                RobloxClient(session),
                GroupRanker(session, config.roblox_api_key, config.auto_rank_enabled),
                bot.home,
            )
            await bot.service.load_settings()
            runner = web.AppRunner(create_app(bot.service, config.game_api_key))
            await runner.setup()
            try:
                await web.TCPSite(runner, "0.0.0.0", config.port).start()
                log.info("Web API listening on port %d", config.port)
                await bot.start(config.discord_token)
            finally:
                await runner.cleanup()
    finally:
        await db.close()


def run() -> None:
    load_dotenv()
    discord.utils.setup_logging(level=logging.INFO)
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
