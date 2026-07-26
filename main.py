import os
import asyncio
import logging
from typing import List, Optional, Dict, Tuple
from enum import Enum

import discord
from discord.ext import commands
from discord import ui
import asyncpg

# =========================
# CONFIG SECTION (EDIT ME)
# =========================

# Discord bot token (set in Railway as env var)
DISCORD_TOKEN = os.getenv("DISCORD_TOKEN")

# Railway Postgres URL (Railway usually sets DATABASE_URL)
DATABASE_URL = os.getenv("DATABASE_URL")

# Allowed roles for logging events (officer roles)
OFFICER_ROLE_IDS = [
    1283223363980103702,  # REPLACE with real officer role IDs
    # ...
]

# Roles that are allowed to mark quizzes as pass/fail
QUIZ_REVIEWER_ROLE_IDS = [
    1129557455244902459,  # e.g. High Command, Inquisitors etc.
    # ...
]

# Channel where completed quiz attempts are sent for review
QUIZ_REVIEW_CHANNEL_ID = 1129557456947781649  # REPLACE with real channel ID

# Channel where promotion notifications are sent (can be same as quiz review)
PROMOTION_CHANNEL_ID = 1129557456947781649  # REPLACE with real channel ID

# High Command role ID to ping for promotions
HIGH_COMMAND_ROLE_ID = 1440166465906016306  # REPLACE with HiCom role ID

# =========================
# RANK SYSTEM CONFIGURATION
# =========================

# Define all rank role IDs (REPLACE with actual role IDs)
RANK_ROLE_IDS = {
    "minor_iii": 1129557455211339825,   # Minor III
    "minor_ii": 1129557455211339826,    # Minor II
    "minor_i": 1129557455244902451,     # Minor I
    "major_iii": 1129557455244902452,   # Major III
    "major_ii": 1129557455244902455,    # Major II
    "major_i": 1129557455244902456,     # Major I
    "ultra_iii": 1149841811884486676,   # Ultra III (Officer apps open)
    "ultra_ii": 1155175565171634297,    # Ultra II
    "ultra_i": 1155175631286444143,     # Ultra I
    "champion": 1000000000000000010,    # Champion
}

# Define rank progression and requirements
RANK_REQUIREMENTS = {
    RANK_ROLE_IDS["minor_iii"]: {
        "current_rank": "Minor III",
        "next_rank": "Minor II",
        "requirements": {
            "events": 5,
            "warfare": 0,
            "training": 0,
            "duels": 0,
            "quiz": False
        }
    },
    RANK_ROLE_IDS["minor_ii"]: {
        "current_rank": "Minor II",
        "next_rank": "Minor I",
        "requirements": {
            "events": 7,
            "warfare": 0,
            "training": 0,
            "duels": 0,
            "quiz": False
        }
    },
    RANK_ROLE_IDS["minor_i"]: {
        "current_rank": "Minor I",
        "next_rank": "Major III",
        "requirements": {
            "events": 8,
            "warfare": 0,
            "training": 0,
            "duels": 0,
            "quiz": True
        }
    },
    RANK_ROLE_IDS["major_iii"]: {
        "current_rank": "Major III",
        "next_rank": "Major II",
        "requirements": {
            "events": 0,
            "warfare": 3,
            "training": 3,
            "duels": 0,
            "quiz": False
        }
    },
    RANK_ROLE_IDS["major_ii"]: {
        "current_rank": "Major II",
        "next_rank": "Major I",
        "requirements": {
            "events": 0,
            "warfare": 5,
            "training": 3,
            "duels": 0,
            "quiz": False
        }
    },
    RANK_ROLE_IDS["major_i"]: {
        "current_rank": "Major I",
        "next_rank": "Ultra III",
        "requirements": {
            "events": 0,
            "warfare": 3,
            "training": 2,
            "duels": 1,
            "quiz": False
        }
    },
    RANK_ROLE_IDS["ultra_iii"]: {
        "current_rank": "Ultra III",
        "next_rank": "Ultra II",
        "requirements": {
            "events": 0,
            "warfare": 4,
            "training": 2,
            "duels": 1,
            "quiz": False
        },
        "note": "Officer Applications Open"
    },
    RANK_ROLE_IDS["ultra_ii"]: {
        "current_rank": "Ultra II",
        "next_rank": "Ultra I",
        "requirements": {
            "events": 0,
            "warfare": 3,
            "training": 2,
            "duels": 3,
            "quiz": False
        }
    },
    RANK_ROLE_IDS["ultra_i"]: {
        "current_rank": "Ultra I",
        "next_rank": "Champion",
        "requirements": {
            "events": 0,
            "warfare": 2,
            "training": 2,
            "duels": 5,
            "quiz": False
        }
    },
    RANK_ROLE_IDS["champion"]: {
        "current_rank": "Champion",
        "next_rank": None,
        "requirements": {},
        "note": "Maximum Rank Achieved!"
    }
}

# Helper to get user's current rank
def get_user_rank(member: discord.Member) -> Optional[Tuple[int, Dict]]:
    """Returns (role_id, rank_info) for the user's highest rank role, or None"""
    for role in member.roles:
        if role.id in RANK_REQUIREMENTS:
            return (role.id, RANK_REQUIREMENTS[role.id])
    return None


async def check_promotion_eligible(member: discord.Member, stats: Dict[str, int], guild: discord.Guild):
    """Check if user meets requirements for next rank and send notification to HiCom"""
    rank_info = get_user_rank(member)
    if not rank_info:
        return
    
    role_id, rank_data = rank_info
    next_rank = rank_data.get("next_rank")
    
    # No promotion if at max rank
    if not next_rank:
        return
    
    requirements = rank_data["requirements"]
    current_rank = rank_data["current_rank"]
    
    # Check if all requirements are met
    total_att = stats["total_attended"]
    warfare_att = stats["warfare_attended"]
    training_att = stats["training_attended"]
    duels_won = stats["duels_won"]
    quiz_passed = bool(stats["quiz_passed"])
    
    req_events = requirements.get("events", 0)
    req_warfare = requirements.get("warfare", 0)
    req_training = requirements.get("training", 0)
    req_duels = requirements.get("duels", 0)
    req_quiz = requirements.get("quiz", False)
    
    # Check each requirement
    if req_events > 0 and total_att < req_events:
        return
    if req_warfare > 0 and warfare_att < req_warfare:
        return
    if req_training > 0 and training_att < req_training:
        return
    if req_duels > 0 and duels_won < req_duels:
        return
    if req_quiz and not quiz_passed:
        return
    
    # All requirements met! Send promotion notification
    promotion_channel = guild.get_channel(PROMOTION_CHANNEL_ID)
    if promotion_channel:
        hicom_role = guild.get_role(HIGH_COMMAND_ROLE_ID)
        ping_text = hicom_role.mention if hicom_role else "@High Command"
        
        promotion_embed = create_styled_embed(
            "Promotion Ready",
            f"{ping_text}\n\n"
            f"**{member.mention}** · {member.display_name}\n"
            f"{current_rank} → **{next_rank}**",
            UIStyle.COLOR_SUCCESS
        )

        requirements_text = []
        if req_events > 0:
            requirements_text.append(f"Events `{total_att}/{req_events}`")
        if req_warfare > 0:
            requirements_text.append(f"Warfare `{warfare_att}/{req_warfare}`")
        if req_training > 0:
            requirements_text.append(f"Training `{training_att}/{req_training}`")
        if req_duels > 0:
            requirements_text.append(f"Duels `{duels_won}/{req_duels}`")
        if req_quiz:
            requirements_text.append("Quiz passed")

        promotion_embed.add_field(
            name="Requirements",
            value=" · ".join(requirements_text),
            inline=False
        )
        
        promotion_embed.set_thumbnail(url=member.display_avatar.url if member.display_avatar else None)
        
        try:
            await promotion_channel.send(
                content=ping_text,
                embed=promotion_embed
            )
        except Exception as e:
            logger.error(f"Failed to send promotion notification: {e}")

# Events that count as warfare (for hosted/attended warfare stats)
WARFARE_EVENT_TYPES = {"raid", "defense", "scrim"}

# Events that count as training
TRAINING_EVENT_TYPES = {"training"}

# Quiz questions (placeholders – edit texts as you like)
QUIZ_QUESTIONS = [
    "How should you behave during raids, trainings and other Covenant events?",
    "Explain the Covenant's uniform policy and how it applies to you.",
    "What is the Covenant's stance on cheating and recording policy?",
    "Explain the Covenant's policy on toxicity and how it applies to you.",
    "Do you understand the rules of the Covenant and promise to follow them?",
]

# =========================
# LOGGING
# =========================

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("halo_group_bot")

# =========================
# DISCORD SETUP
# =========================

intents = discord.Intents.default()
intents.message_content = True
intents.members = True
intents.guilds = True
intents.reactions = True

bot = commands.Bot(
    command_prefix=("!", "?"),  # supports both ! and ?
    intents=intents,
    help_command=None,  # you can implement custom help later
)

# =========================
# POSTGRES / ASYNCPG
# =========================

pool: Optional[asyncpg.Pool] = None


async def init_db():
    global pool
    if not DATABASE_URL:
        raise RuntimeError("DATABASE_URL environment variable not set.")

    # On Railway, this should work directly. If SSL is required:
    # pool = await asyncpg.create_pool(DATABASE_URL, ssl="require")
    pool = await asyncpg.create_pool(DATABASE_URL)

    async with pool.acquire() as conn:
        # Users table
        await conn.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                id SERIAL PRIMARY KEY,
                discord_id BIGINT UNIQUE NOT NULL,
                roblox_user_id BIGINT,
                quiz_passed BOOLEAN DEFAULT FALSE
            );
            """
        )

        # Events table
        await conn.execute(
            """
            CREATE TABLE IF NOT EXISTS events (
                id SERIAL PRIMARY KEY,
                event_type TEXT NOT NULL,
                host_discord_id BIGINT NOT NULL,
                cohost_discord_id BIGINT,
                timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
            """
        )

        # Attendance table
        await conn.execute(
            """
            CREATE TABLE IF NOT EXISTS event_attendance (
                id SERIAL PRIMARY KEY,
                event_id INTEGER REFERENCES events(id) ON DELETE CASCADE,
                user_discord_id BIGINT NOT NULL
            );
            """
        )

        # Duels table
        await conn.execute(
            """
            CREATE TABLE IF NOT EXISTS duels (
                id SERIAL PRIMARY KEY,
                winner_discord_id BIGINT NOT NULL,
                loser_discord_id BIGINT NOT NULL,
                timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
            """
        )

    logger.info("Postgres database initialized.")


# =========================
# DATABASE HELPERS
# =========================

async def ensure_user(discord_id: int):
    """Ensure a user row exists for this Discord ID."""
    async with pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO users (discord_id)
            VALUES ($1)
            ON CONFLICT (discord_id) DO NOTHING;
            """,
            discord_id,
        )


async def set_quiz_passed(discord_id: int, passed: bool):
    await ensure_user(discord_id)
    async with pool.acquire() as conn:
        await conn.execute(
            """
            UPDATE users
            SET quiz_passed = $1
            WHERE discord_id = $2;
            """,
            passed,
            discord_id,
        )


async def get_quiz_passed(discord_id: int) -> bool:
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            SELECT quiz_passed
            FROM users
            WHERE discord_id = $1;
            """,
            discord_id,
        )

    if not row:
        return False
    return bool(row["quiz_passed"])


async def log_event(
    event_type: str,
    host_id: int,
    cohost_id: Optional[int],
    attendee_ids: List[int],
) -> int:
    """Create an event and event_attendance rows. Returns event_id."""
    # Deduplicate attendees
    unique_attendees = list(dict.fromkeys(attendee_ids))

    async with pool.acquire() as conn:
        # Ensure host/cohost/users exist
        await ensure_user(host_id)
        if cohost_id:
            await ensure_user(cohost_id)
        for uid in unique_attendees:
            await ensure_user(uid)

        row = await conn.fetchrow(
            """
            INSERT INTO events (event_type, host_discord_id, cohost_discord_id)
            VALUES ($1, $2, $3)
            RETURNING id;
            """,
            event_type,
            host_id,
            cohost_id,
        )
        event_id = row["id"]

        for uid in unique_attendees:
            await conn.execute(
                """
                INSERT INTO event_attendance (event_id, user_discord_id)
                VALUES ($1, $2);
                """,
                event_id,
                uid,
            )

    return event_id


async def log_duel_result(winner_id: int, loser_id: int):
    async with pool.acquire() as conn:
        await ensure_user(winner_id)
        await ensure_user(loser_id)
        await conn.execute(
            """
            INSERT INTO duels (winner_discord_id, loser_discord_id)
            VALUES ($1, $2);
            """,
            winner_id,
            loser_id,
        )


async def get_user_stats(discord_id: int) -> Dict[str, int]:
    await ensure_user(discord_id)

    async with pool.acquire() as conn:
        # Total hosted
        total_hosted = await conn.fetchval(
            """
            SELECT COUNT(*) FROM events
            WHERE host_discord_id = $1 OR cohost_discord_id = $1;
            """,
            discord_id,
        )

        # Warfare hosted
        warfare_hosted = await conn.fetchval(
            """
            SELECT COUNT(*) FROM events
            WHERE (host_discord_id = $1 OR cohost_discord_id = $1)
              AND event_type = ANY($2::text[]);
            """,
            discord_id,
            list(WARFARE_EVENT_TYPES),
        )

        # Total attended
        total_attended = await conn.fetchval(
            """
            SELECT COUNT(*)
            FROM event_attendance
            WHERE user_discord_id = $1;
            """,
            discord_id,
        )

        # Warfare attended
        warfare_attended = await conn.fetchval(
            """
            SELECT COUNT(*)
            FROM event_attendance ea
            JOIN events e ON ea.event_id = e.id
            WHERE ea.user_discord_id = $1
              AND e.event_type = ANY($2::text[]);
            """,
            discord_id,
            list(WARFARE_EVENT_TYPES),
        )

        # Training attended
        training_attended = await conn.fetchval(
            """
            SELECT COUNT(*)
            FROM event_attendance ea
            JOIN events e ON ea.event_id = e.id
            WHERE ea.user_discord_id = $1
              AND e.event_type = ANY($2::text[]);
            """,
            discord_id,
            list(TRAINING_EVENT_TYPES),
        )

        # Duels won
        duels_won = await conn.fetchval(
            """
            SELECT COUNT(*)
            FROM duels
            WHERE winner_discord_id = $1;
            """,
            discord_id,
        )

    quiz_passed = await get_quiz_passed(discord_id)

    return {
        "total_hosted": total_hosted or 0,
        "warfare_hosted": warfare_hosted or 0,
        "total_attended": total_attended or 0,
        "warfare_attended": warfare_attended or 0,
        "training_attended": training_attended or 0,
        "duels_won": duels_won or 0,
        "quiz_passed": int(quiz_passed),
    }


def make_progress_bar(current: int, required: int, length: int = 10) -> str:
    if required <= 0:
        return "─" * length
    ratio = max(0.0, min(1.0, current / required))
    filled = int(round(ratio * length))
    return "▓" * filled + "░" * (length - filled)


def status_mark(done: bool) -> str:
    return "✓" if done else "·"


# =========================
# UI COMPONENTS
# =========================

class UIStyle:
    """Covenant visual system — muted steel, bronze accent, no decorative noise."""
    COLOR_PRIMARY = discord.Color.from_rgb(122, 104, 78)   # Bronze
    COLOR_NEUTRAL = discord.Color.from_rgb(58, 66, 74)     # Slate
    COLOR_SUCCESS = discord.Color.from_rgb(90, 128, 102)   # Sage
    COLOR_ERROR = discord.Color.from_rgb(150, 72, 72)      # Crimson
    COLOR_INFO = discord.Color.from_rgb(88, 108, 124)      # Steel
    COLOR_WARNING = discord.Color.from_rgb(168, 132, 72)   # Amber

    FOOTER = "Covenant"
    AUTHOR = "Covenant"


class MainMenuView(ui.View):
    """Main menu with buttons for all major features"""
    
    def __init__(self, ctx: commands.Context):
        super().__init__(timeout=300)
        self.ctx = ctx
        self.is_officer = isinstance(ctx.author, discord.Member) and is_officer(ctx.author)
        
        # Add buttons conditionally based on permissions
        if self.is_officer:
            self.add_item(LogEventButton())
            self.add_item(ReportDuelButton())
        
        self.add_item(ChallengeButton())
        self.add_item(ProgressButton())
        self.add_item(QuizButton())
        self.add_item(HelpButton())
    
    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return interaction.user.id == self.ctx.author.id
    
    async def on_timeout(self):
        for item in self.children:
            item.disabled = True
        try:
            await self.message.edit(view=self)
        except:
            pass


class LogEventButton(ui.Button):
    def __init__(self):
        super().__init__(
            label="Log Event",
            style=discord.ButtonStyle.primary,
            custom_id="log_event"
        )

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.defer()
        view = EventTypeSelectView(interaction)
        embed = create_styled_embed(
            "Log Event",
            "Choose an event type.",
            UIStyle.COLOR_NEUTRAL
        )
        await interaction.followup.send(embed=embed, view=view, ephemeral=True)


class ReportDuelButton(ui.Button):
    def __init__(self):
        super().__init__(
            label="Report Duel",
            style=discord.ButtonStyle.primary,
            custom_id="report_duel"
        )

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.defer()
        view = DuelReportView(interaction)
        embed = create_styled_embed(
            "Report Duel",
            "Select winner and loser, then submit.",
            UIStyle.COLOR_NEUTRAL
        )
        await interaction.followup.send(embed=embed, view=view, ephemeral=True)


class ChallengeButton(ui.Button):
    def __init__(self):
        super().__init__(
            label="Challenge",
            style=discord.ButtonStyle.secondary,
            custom_id="challenge"
        )

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.defer()
        view = ChallengeSelectView(interaction)
        embed = create_styled_embed(
            "Challenge",
            "Select an opponent.",
            UIStyle.COLOR_NEUTRAL
        )
        await interaction.followup.send(embed=embed, view=view, ephemeral=True)


class ProgressButton(ui.Button):
    def __init__(self):
        super().__init__(
            label="Progress",
            style=discord.ButtonStyle.secondary,
            custom_id="progress"
        )

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)

        stats = await get_user_stats(interaction.user.id)
        embed = create_progress_embed(interaction.user, stats)

        if isinstance(interaction.user, discord.Member):
            await check_promotion_eligible(interaction.user, stats, interaction.guild)

        await interaction.followup.send(embed=embed, ephemeral=True)


class QuizButton(ui.Button):
    def __init__(self):
        super().__init__(
            label="Quiz",
            style=discord.ButtonStyle.secondary,
            custom_id="quiz"
        )

    async def callback(self, interaction: discord.Interaction):
        if not isinstance(interaction.user, discord.Member):
            await interaction.response.send_message(
                embed=create_styled_embed(
                    "Unavailable",
                    "Use this command in a server.",
                    UIStyle.COLOR_ERROR
                ),
                ephemeral=True
            )
            return

        if not any(r.id == RANK_ROLE_IDS["minor_i"] for r in interaction.user.roles):
            await interaction.response.send_message(
                embed=create_styled_embed(
                    "Restricted",
                    "Quiz is available to Minor I only.",
                    UIStyle.COLOR_ERROR
                ),
                ephemeral=True
            )
            return

        await interaction.response.defer(ephemeral=True)
        await start_quiz_flow(interaction.user, interaction.guild)
        await interaction.followup.send(
            embed=create_styled_embed(
                "Quiz Started",
                "Continue in your DMs.",
                UIStyle.COLOR_SUCCESS
            ),
            ephemeral=True
        )


class HelpButton(ui.Button):
    def __init__(self):
        super().__init__(
            label="Help",
            style=discord.ButtonStyle.secondary,
            custom_id="help"
        )

    async def callback(self, interaction: discord.Interaction):
        embed = create_help_embed()
        await interaction.response.send_message(embed=embed, ephemeral=True)


class EventTypeSelectView(ui.View):
    """Interactive event type selection with buttons"""

    def __init__(self, interaction: discord.Interaction):
        super().__init__(timeout=180)
        self.interaction = interaction
        self.selected_type = None

        event_types = [
            "Raid",
            "Defense",
            "Scrim",
            "Training",
            "Gamenight",
            "Recruitment",
            "Other",
        ]

        for name in event_types:
            button = ui.Button(label=name, style=discord.ButtonStyle.secondary)
            button.callback = self.create_callback(name.lower())
            self.add_item(button)

    def create_callback(self, event_type: str):
        async def callback(interaction: discord.Interaction):
            self.selected_type = event_type
            await interaction.response.defer()
            await self.proceed_to_cohost(interaction)
        return callback

    async def proceed_to_cohost(self, interaction: discord.Interaction):
        view = CoHostSelectView(self.interaction, self.selected_type)
        embed = create_styled_embed(
            "Co-Host",
            f"**{self.selected_type.capitalize()}**\n\nSelect a co-host, or continue without one.",
            UIStyle.COLOR_NEUTRAL
        )
        await interaction.followup.send(embed=embed, view=view, ephemeral=True)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return interaction.user.id == self.interaction.user.id


class CoHostSelectView(ui.View):
    """Select co-host with user select menu"""

    def __init__(self, interaction: discord.Interaction, event_type: str):
        super().__init__(timeout=180)
        self.interaction = interaction
        self.event_type = event_type
        self.cohost = None

        self.add_item(CoHostSelect())

        no_cohost_btn = ui.Button(label="No Co-Host", style=discord.ButtonStyle.secondary)
        no_cohost_btn.callback = self.no_cohost_callback
        self.add_item(no_cohost_btn)

    async def no_cohost_callback(self, interaction: discord.Interaction):
        await interaction.response.defer()
        await self.proceed_to_attendees(interaction)

    async def proceed_to_attendees(self, interaction: discord.Interaction):
        view = AttendeeSelectView(self.interaction, self.event_type, self.cohost)
        cohost_text = self.cohost.display_name if self.cohost else "None"
        embed = create_styled_embed(
            "Attendees",
            f"**{self.event_type.capitalize()}** · Co-host: **{cohost_text}**\n\n"
            "Select attendees, then finish.",
            UIStyle.COLOR_NEUTRAL
        )
        await interaction.followup.send(embed=embed, view=view, ephemeral=True)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return interaction.user.id == self.interaction.user.id


class CoHostSelect(ui.UserSelect):
    def __init__(self):
        super().__init__(
            placeholder="Co-host…",
            min_values=1,
            max_values=1
        )

    async def callback(self, interaction: discord.Interaction):
        view: CoHostSelectView = self.view
        view.cohost = self.values[0]
        await interaction.response.defer()
        await view.proceed_to_attendees(interaction)


class AttendeeSelectView(ui.View):
    """Select multiple attendees"""

    def __init__(self, interaction: discord.Interaction, event_type: str, cohost: Optional[discord.Member]):
        super().__init__(timeout=300)
        self.interaction = interaction
        self.event_type = event_type
        self.cohost = cohost
        self.attendees = []

        self.add_item(AttendeeSelect())

        finish_btn = ui.Button(label="Log Event", style=discord.ButtonStyle.primary)
        finish_btn.callback = self.finish_callback
        self.add_item(finish_btn)

    async def finish_callback(self, interaction: discord.Interaction):
        await interaction.response.defer()

        if not self.attendees:
            await interaction.followup.send(
                embed=create_styled_embed(
                    "Incomplete",
                    "Select at least one attendee.",
                    UIStyle.COLOR_WARNING
                ),
                ephemeral=True
            )
            return

        attendee_ids = [a.id for a in self.attendees]
        attendee_ids.append(interaction.user.id)  # Host
        if self.cohost:
            attendee_ids.append(self.cohost.id)

        event_id = await log_event(
            self.event_type,
            interaction.user.id,
            self.cohost.id if self.cohost else None,
            attendee_ids
        )

        cohost_text = f"Co-host {self.cohost.mention}" if self.cohost else "No co-host"
        attendee_list = ", ".join([a.mention for a in self.attendees[:10]])
        if len(self.attendees) > 10:
            attendee_list += f" +{len(self.attendees) - 10} more"

        embed = create_styled_embed(
            "Event Logged",
            f"**#{event_id}** · {self.event_type.capitalize()}\n"
            f"Host {interaction.user.mention} · {cohost_text}\n"
            f"Attendees ({len(self.attendees)}): {attendee_list}",
            UIStyle.COLOR_SUCCESS
        )
        await interaction.followup.send(embed=embed)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return interaction.user.id == self.interaction.user.id


class AttendeeSelect(ui.UserSelect):
    def __init__(self):
        super().__init__(
            placeholder="Attendees…",
            min_values=1,
            max_values=25
        )

    async def callback(self, interaction: discord.Interaction):
        view: AttendeeSelectView = self.view

        for user in self.values:
            if user not in view.attendees:
                view.attendees.append(user)

        attendee_names = ", ".join([a.display_name for a in view.attendees[:20]])
        if len(view.attendees) > 20:
            attendee_names += f" +{len(view.attendees) - 20} more"

        await interaction.response.send_message(
            embed=create_styled_embed(
                "Attendees",
                f"**{len(view.attendees)}** selected\n{attendee_names}\n\n"
                "Add more, or log the event.",
                UIStyle.COLOR_INFO
            ),
            ephemeral=True
        )


class SupervisorSelectView(ui.View):
    """Select supervising officer for duel"""
    
    def __init__(self, opponent: discord.Member, challenger: discord.User, channel: discord.TextChannel, duel_link: str):
        super().__init__(timeout=180)
        self.opponent = opponent
        self.challenger = challenger
        self.channel = channel
        self.duel_link = duel_link
        self.supervisor = None
        
        self.add_item(SupervisorSelect())
        
        no_supervisor_btn = ui.Button(label="No Supervisor", style=discord.ButtonStyle.secondary)
        no_supervisor_btn.callback = self.no_supervisor_callback
        self.add_item(no_supervisor_btn)

    async def no_supervisor_callback(self, interaction: discord.Interaction):
        await interaction.response.defer()
        await self.proceed_with_challenge(interaction)

    async def proceed_with_challenge(self, interaction: discord.Interaction):
        def response_check(m: discord.Message):
            return (
                m.author.id == self.opponent.id
                and m.channel == self.channel
                and m.content.lower() in ("yes", "no", "y", "n", "accept", "decline")
            )

        supervisor_text = f"\nSupervisor: {self.supervisor.mention}" if self.supervisor else ""

        challenge_embed = create_styled_embed(
            "Duel Challenge",
            f"{self.opponent.mention} — challenged by {self.challenger.mention}.{supervisor_text}\n\n"
            "Reply `accept` or `decline` within 60 seconds.",
            UIStyle.COLOR_WARNING
        )
        challenge_embed.set_thumbnail(url=self.challenger.display_avatar.url if self.challenger.display_avatar else None)

        await self.channel.send(embed=challenge_embed)

        try:
            reply = await bot.wait_for("message", check=response_check, timeout=60)
        except asyncio.TimeoutError:
            timeout_embed = create_styled_embed(
                "Challenge Expired",
                f"{self.opponent.mention} did not respond. Challenge cancelled.",
                UIStyle.COLOR_ERROR
            )
            await self.channel.send(embed=timeout_embed)
            return

        answer = reply.content.lower()
        if answer in ("no", "n", "decline"):
            declined_embed = create_styled_embed(
                "Challenge Declined",
                f"{self.opponent.mention} declined.",
                UIStyle.COLOR_ERROR
            )
            await self.channel.send(embed=declined_embed)
            return

        accepted_embed = create_styled_embed(
            "Challenge Accepted",
            f"{self.opponent.mention} accepted. Match details sent via DM.",
            UIStyle.COLOR_SUCCESS
        )
        await self.channel.send(embed=accepted_embed)

        recipients = [self.challenger, self.opponent]
        if self.supervisor:
            recipients.append(self.supervisor)

        for user in recipients:
            try:
                dm = await user.create_dm()

                if user == self.supervisor:
                    dm_embed = create_styled_embed(
                        "Duel Supervision",
                        f"**{self.challenger.mention}** vs **{self.opponent.mention}**\n\n"
                        f"{self.duel_link}",
                        UIStyle.COLOR_INFO
                    )
                else:
                    supervisor_info = f"\nSupervisor: {self.supervisor.mention}" if self.supervisor else ""
                    dm_embed = create_styled_embed(
                        "Duel",
                        f"**{self.challenger.mention}** vs **{self.opponent.mention}**{supervisor_info}\n\n"
                        f"{self.duel_link}",
                        UIStyle.COLOR_PRIMARY
                    )

                dm_embed.add_field(
                    name="Afterward",
                    value="An officer will report the result from the menu.",
                    inline=False
                )
                await dm.send(embed=dm_embed)
            except Exception:
                pass


class SupervisorSelect(ui.UserSelect):
    def __init__(self):
        super().__init__(
            placeholder="Supervisor (optional)…",
            min_values=1,
            max_values=1
        )

    async def callback(self, interaction: discord.Interaction):
        view: SupervisorSelectView = self.view
        view.supervisor = self.values[0]

        await interaction.response.send_message(
            embed=create_styled_embed(
                "Supervisor Set",
                f"{view.supervisor.mention} — sending challenge.",
                UIStyle.COLOR_INFO
            ),
            ephemeral=True
        )

        await view.proceed_with_challenge(interaction)


class DuelLinkModal(ui.Modal, title="Duel Link"):
    """Modal for entering custom Roblox private server link"""

    duel_link = ui.TextInput(
        label="Private server link",
        placeholder="https://www.roblox.com/games/...",
        required=True,
        style=discord.TextStyle.short,
        max_length=500
    )

    def __init__(self, opponent: discord.Member, challenger: discord.User, channel: discord.TextChannel):
        super().__init__()
        self.opponent = opponent
        self.challenger = challenger
        self.channel = channel

    async def on_submit(self, interaction: discord.Interaction):
        duel_link = self.duel_link.value.strip()

        if not (duel_link.startswith("http://") or duel_link.startswith("https://")):
            await interaction.response.send_message(
                embed=create_styled_embed(
                    "Invalid Link",
                    "Provide a valid URL (http:// or https://).",
                    UIStyle.COLOR_ERROR
                ),
                ephemeral=True
            )
            return

        await interaction.response.defer()
        view = SupervisorSelectView(self.opponent, self.challenger, self.channel, duel_link)
        embed = create_styled_embed(
            "Supervisor",
            "Select an officer to supervise, or continue without one.",
            UIStyle.COLOR_NEUTRAL
        )
        await interaction.followup.send(embed=embed, view=view, ephemeral=True)


class ChallengeSelectView(ui.View):
    """Select opponent for challenge"""

    def __init__(self, interaction: discord.Interaction):
        super().__init__(timeout=180)
        self.interaction = interaction
        self.add_item(OpponentSelect())

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return interaction.user.id == self.interaction.user.id


class OpponentSelect(ui.UserSelect):
    def __init__(self):
        super().__init__(
            placeholder="Opponent…",
            min_values=1,
            max_values=1
        )

    async def callback(self, interaction: discord.Interaction):
        opponent = self.values[0]
        challenger = interaction.user

        if opponent.bot:
            await interaction.response.send_message(
                embed=create_styled_embed(
                    "Invalid Target",
                    "You cannot challenge a bot.",
                    UIStyle.COLOR_ERROR
                ),
                ephemeral=True
            )
            return

        if opponent.id == challenger.id:
            await interaction.response.send_message(
                embed=create_styled_embed(
                    "Invalid Target",
                    "You cannot challenge yourself.",
                    UIStyle.COLOR_ERROR
                ),
                ephemeral=True
            )
            return

        modal = DuelLinkModal(opponent, challenger, interaction.channel)
        await interaction.response.send_modal(modal)


class DuelReportView(ui.View):
    """Report duel results with winner/loser selection"""

    def __init__(self, interaction: discord.Interaction):
        super().__init__(timeout=180)
        self.interaction = interaction
        self.winner = None
        self.loser = None

        self.add_item(WinnerSelect())
        self.add_item(LoserSelect())

        submit_btn = ui.Button(label="Submit", style=discord.ButtonStyle.primary)
        submit_btn.callback = self.submit_callback
        self.add_item(submit_btn)

    async def submit_callback(self, interaction: discord.Interaction):
        if not self.winner or not self.loser:
            await interaction.response.send_message(
                embed=create_styled_embed(
                    "Incomplete",
                    "Select both winner and loser.",
                    UIStyle.COLOR_WARNING
                ),
                ephemeral=True
            )
            return

        if self.winner.id == self.loser.id:
            await interaction.response.send_message(
                embed=create_styled_embed(
                    "Invalid Result",
                    "Winner and loser must be different people.",
                    UIStyle.COLOR_ERROR
                ),
                ephemeral=True
            )
            return

        await interaction.response.defer()

        await log_duel_result(self.winner.id, self.loser.id)

        result_embed = create_styled_embed(
            "Duel Recorded",
            f"**Winner** {self.winner.mention}\n"
            f"**Loser** {self.loser.mention}\n"
            f"Recorded by {interaction.user.mention}",
            UIStyle.COLOR_SUCCESS
        )
        result_embed.set_thumbnail(url=self.winner.display_avatar.url if self.winner.display_avatar else None)

        await interaction.channel.send(embed=result_embed)

        for user, is_winner in [(self.winner, True), (self.loser, False)]:
            try:
                dm = await user.create_dm()
                if is_winner:
                    dm_embed = create_styled_embed(
                        "Duel Won",
                        f"Victory recorded against {self.loser.mention}.\n"
                        f"Logged by {interaction.user.mention}.",
                        UIStyle.COLOR_SUCCESS
                    )
                else:
                    dm_embed = create_styled_embed(
                        "Duel Result",
                        f"Result recorded against {self.winner.mention}.\n"
                        f"Logged by {interaction.user.mention}.",
                        UIStyle.COLOR_INFO
                    )
                await dm.send(embed=dm_embed)
            except Exception:
                pass

        await interaction.followup.send(
            embed=create_styled_embed(
                "Recorded",
                "Result saved. Participants notified.",
                UIStyle.COLOR_SUCCESS
            ),
            ephemeral=True
        )

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return interaction.user.id == self.interaction.user.id


class WinnerSelect(ui.UserSelect):
    def __init__(self):
        super().__init__(
            placeholder="Winner…",
            min_values=1,
            max_values=1,
            row=0
        )

    async def callback(self, interaction: discord.Interaction):
        view: DuelReportView = self.view
        view.winner = self.values[0]
        await interaction.response.send_message(
            embed=create_styled_embed(
                "Winner",
                f"{view.winner.mention} — select the loser, then submit.",
                UIStyle.COLOR_INFO
            ),
            ephemeral=True
        )


class LoserSelect(ui.UserSelect):
    def __init__(self):
        super().__init__(
            placeholder="Loser…",
            min_values=1,
            max_values=1,
            row=1
        )

    async def callback(self, interaction: discord.Interaction):
        view: DuelReportView = self.view
        view.loser = self.values[0]
        await interaction.response.send_message(
            embed=create_styled_embed(
                "Loser",
                f"{view.loser.mention} — submit when ready.",
                UIStyle.COLOR_INFO
            ),
            ephemeral=True
        )


def create_styled_embed(title: str, description: str, color: discord.Color) -> discord.Embed:
    """Create a consistently styled embed"""
    embed = discord.Embed(
        title=title,
        description=description,
        color=color,
        timestamp=discord.utils.utcnow()
    )
    embed.set_author(name=UIStyle.AUTHOR)
    embed.set_footer(text=UIStyle.FOOTER)
    return embed


def create_main_menu_embed(member: discord.Member, is_officer: bool) -> discord.Embed:
    """Create the main menu embed"""
    lines = []
    if is_officer:
        lines.append("**Officer** — Log Event · Report Duel")
    lines.append("**Member** — Challenge · Progress · Quiz")
    lines.append("**Help** — Commands and usage")

    embed = discord.Embed(
        title="Command Menu",
        description=f"{member.mention}\n\n" + "\n".join(lines),
        color=UIStyle.COLOR_NEUTRAL,
        timestamp=discord.utils.utcnow()
    )
    embed.set_author(name=UIStyle.AUTHOR)
    embed.set_footer(text=UIStyle.FOOTER)
    embed.set_thumbnail(url=member.display_avatar.url if member.display_avatar else None)
    return embed


def create_help_embed() -> discord.Embed:
    """Create comprehensive help embed"""
    embed = discord.Embed(
        title="Commands",
        description="Primary actions live in the menu. Direct commands below.",
        color=UIStyle.COLOR_NEUTRAL,
        timestamp=discord.utils.utcnow()
    )
    embed.set_author(name=UIStyle.AUTHOR)

    embed.add_field(
        name="`!menu`",
        value="Open the interactive menu — events, duels, challenges, progress, quiz.",
        inline=False
    )
    embed.add_field(
        name="`!progress` · `!stats`",
        value="View rank progress and stats. Optional: `!progress @member`",
        inline=False
    )
    embed.add_field(
        name="`!help`",
        value="Show this reference.",
        inline=False
    )
    embed.set_footer(text=UIStyle.FOOTER)
    return embed


def create_progress_embed(member: discord.Member, stats: Dict[str, int]) -> discord.Embed:
    """Create progress embed with rank-specific requirements"""
    total_att = stats["total_attended"]
    warfare_att = stats["warfare_attended"]
    training_att = stats["training_attended"]
    duels_won = stats["duels_won"]
    quiz_passed = bool(stats["quiz_passed"])

    rank_info = get_user_rank(member)

    if rank_info:
        role_id, rank_data = rank_info
        current_rank = rank_data["current_rank"]
        next_rank = rank_data["next_rank"]
        requirements = rank_data["requirements"]
        note = rank_data.get("note", "")
    else:
        current_rank = "Unranked"
        next_rank = "Minor III"
        requirements = {"events": 0, "warfare": 0, "training": 0, "duels": 0, "quiz": False}
        note = "No rank role assigned."

    req_events = requirements.get("events", 0)
    req_warfare = requirements.get("warfare", 0)
    req_training = requirements.get("training", 0)
    req_duels = requirements.get("duels", 0)
    req_quiz = requirements.get("quiz", False)

    if next_rank:
        description = f"**{current_rank}** → **{next_rank}**"
        if note:
            description += f"\n{note}"
    else:
        description = f"**{current_rank}**"
        if note:
            description += f"\n{note}"

    embed = discord.Embed(
        title=member.display_name,
        description=description,
        color=UIStyle.COLOR_NEUTRAL,
        timestamp=discord.utils.utcnow()
    )
    embed.set_author(name=UIStyle.AUTHOR)
    embed.set_thumbnail(url=member.display_avatar.url if member.display_avatar else None)

    if next_rank:
        total_items = 0
        total_progress = 0

        if req_events > 0:
            total_items += 1
            if total_att >= req_events:
                total_progress += 1

        if req_warfare > 0:
            total_items += 1
            if warfare_att >= req_warfare:
                total_progress += 1

        if req_training > 0:
            total_items += 1
            if training_att >= req_training:
                total_progress += 1

        if req_duels > 0:
            total_items += 1
            if duels_won >= req_duels:
                total_progress += 1

        if req_quiz:
            total_items += 1
            if quiz_passed:
                total_progress += 1

        if total_items > 0:
            completion = int((total_progress / total_items) * 100)
            embed.add_field(
                name="Completion",
                value=f"`{make_progress_bar(total_progress, total_items, 14)}`  **{completion}%**  ·  {total_progress}/{total_items}",
                inline=False
            )

        if req_events > 0:
            embed.add_field(
                name=f"{status_mark(total_att >= req_events)} Events",
                value=f"`{make_progress_bar(total_att, req_events, 10)}`  {total_att}/{req_events}",
                inline=True
            )

        if req_warfare > 0:
            embed.add_field(
                name=f"{status_mark(warfare_att >= req_warfare)} Warfare",
                value=f"`{make_progress_bar(warfare_att, req_warfare, 10)}`  {warfare_att}/{req_warfare}",
                inline=True
            )

        if req_training > 0:
            embed.add_field(
                name=f"{status_mark(training_att >= req_training)} Training",
                value=f"`{make_progress_bar(training_att, req_training, 10)}`  {training_att}/{req_training}",
                inline=True
            )

        if req_duels > 0:
            embed.add_field(
                name=f"{status_mark(duels_won >= req_duels)} Duels",
                value=f"`{make_progress_bar(duels_won, req_duels, 10)}`  {duels_won}/{req_duels}",
                inline=True
            )

        if req_quiz:
            quiz_value = "Passed" if quiz_passed else "Not completed"
            embed.add_field(
                name=f"{status_mark(quiz_passed)} Quiz",
                value=quiz_value,
                inline=True
            )

    embed.add_field(
        name="Record",
        value=(
            f"Events `{total_att}`  ·  Warfare `{warfare_att}`  ·  Training `{training_att}`\n"
            f"Duels won `{duels_won}`  ·  Hosted `{stats['total_hosted']}`"
        ),
        inline=False
    )

    embed.set_footer(text=UIStyle.FOOTER)
    return embed


class QuizConfirmView(discord.ui.View):
    """View for confirming quiz answers"""
    def __init__(self, user_id: int):
        super().__init__(timeout=120)
        self.user_id = user_id
        self.confirmed = None

    @discord.ui.button(label="Confirm", style=discord.ButtonStyle.primary)
    async def confirm_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.user_id:
            await interaction.response.send_message("This quiz belongs to someone else.", ephemeral=True)
            return
        self.confirmed = True
        self.stop()
        await interaction.response.defer()

    @discord.ui.button(label="Rewrite", style=discord.ButtonStyle.secondary)
    async def reanswer_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.user_id:
            await interaction.response.send_message("This quiz belongs to someone else.", ephemeral=True)
            return
        self.confirmed = False
        self.stop()
        await interaction.response.defer()


async def start_quiz_flow(user: discord.Member, guild: discord.Guild):
    """Quiz flow with button-based confirmation"""
    try:
        dm = await user.create_dm()
    except Exception:
        return

    welcome_embed = create_styled_embed(
        "Rank Quiz",
        "Minor I → Major III\n\n"
        f"{len(QUIZ_QUESTIONS)} questions. Type each answer, then confirm or rewrite.\n"
        "Staff will review your submission.",
        UIStyle.COLOR_NEUTRAL
    )
    await dm.send(embed=welcome_embed)

    answers: List[str] = []

    def dm_msg_check(m: discord.Message):
        return m.author.id == user.id and isinstance(m.channel, discord.DMChannel)

    for index, question in enumerate(QUIZ_QUESTIONS, start=1):
        while True:
            question_embed = create_styled_embed(
                f"Question {index}/{len(QUIZ_QUESTIONS)}",
                question,
                UIStyle.COLOR_NEUTRAL
            )
            question_embed.set_footer(text=f"{UIStyle.FOOTER} · Reply below")

            try:
                await dm.send(embed=question_embed)
                answer_msg = await bot.wait_for("message", check=dm_msg_check, timeout=300)
            except asyncio.TimeoutError:
                timeout_embed = create_styled_embed(
                    "Quiz Timed Out",
                    "Session ended. Use `!menu` to restart.",
                    UIStyle.COLOR_ERROR
                )
                await dm.send(embed=timeout_embed)
                return

            answer_text = answer_msg.content.strip()

            confirm_embed = create_styled_embed(
                "Confirm Answer",
                f"```{answer_text}```\n\nConfirm to continue, or rewrite.",
                UIStyle.COLOR_WARNING
            )

            view = QuizConfirmView(user.id)
            confirm_msg = await dm.send(embed=confirm_embed, view=view)

            await view.wait()

            if view.confirmed is None:
                timeout_embed = create_styled_embed(
                    "Quiz Timed Out",
                    "Session ended. Use `!menu` to restart.",
                    UIStyle.COLOR_ERROR
                )
                await dm.send(embed=timeout_embed)
                return

            for item in view.children:
                item.disabled = True
            await confirm_msg.edit(view=view)

            if view.confirmed:
                answers.append(answer_text)
                if index < len(QUIZ_QUESTIONS):
                    progress_embed = create_styled_embed(
                        "Saved",
                        f"Next: question {index + 1}.",
                        UIStyle.COLOR_SUCCESS
                    )
                    await dm.send(embed=progress_embed)
                break
            else:
                retry_embed = create_styled_embed(
                    "Rewrite",
                    "Type your new answer.",
                    UIStyle.COLOR_INFO
                )
                await dm.send(embed=retry_embed)

    review_channel = guild.get_channel(QUIZ_REVIEW_CHANNEL_ID)
    if review_channel is None:
        error_embed = create_styled_embed(
            "Configuration Error",
            "Review channel is not configured. Contact an administrator.",
            UIStyle.COLOR_ERROR
        )
        await dm.send(embed=error_embed)
        return

    embed = discord.Embed(
        title="Quiz Submission",
        description=(
            f"**{user.mention}** · {user.display_name}\n"
            f"Minor I → Major III · {discord.utils.format_dt(discord.utils.utcnow(), 'R')}"
        ),
        color=UIStyle.COLOR_NEUTRAL,
        timestamp=discord.utils.utcnow()
    )
    embed.set_author(name=UIStyle.AUTHOR)

    for i, (q, a) in enumerate(zip(QUIZ_QUESTIONS, answers), start=1):
        embed.add_field(
            name=f"Q{i}",
            value=q,
            inline=False
        )
        embed.add_field(
            name="Answer",
            value=f"```{a}```",
            inline=False
        )

    embed.set_footer(text=f"User ID: {user.id}")
    embed.set_thumbnail(url=user.display_avatar.url if user.display_avatar else None)

    msg = await review_channel.send(
        content="Quiz submission ready for review.",
        embed=embed
    )
    try:
        await msg.add_reaction("✅")  # pass
        await msg.add_reaction("❌")  # fail
    except Exception:
        pass

    completion_embed = create_styled_embed(
        "Submitted",
        "Your quiz is with staff. You’ll get a DM when it’s reviewed.",
        UIStyle.COLOR_SUCCESS
    )
    await dm.send(embed=completion_embed)


# =========================
# PERMISSION HELPERS
# =========================

def has_any_role(member: discord.Member, role_ids: List[int]) -> bool:
    return any(r.id in role_ids for r in member.roles)


def is_officer(member: discord.Member) -> bool:
    return has_any_role(member, OFFICER_ROLE_IDS)


# =========================
# BOT EVENTS
# =========================

@bot.event
async def on_ready():
    logger.info(f"Logged in as {bot.user} (ID: {bot.user.id})")
    logger.info("Covenant bot ready.")
    logger.info("------")

    activity = discord.Activity(
        type=discord.ActivityType.watching,
        name="!menu"
    )
    await bot.change_presence(activity=activity)


@bot.event
async def on_raw_reaction_add(payload: discord.RawReactionActionEvent):
    """
    Handles quiz review reactions in the review channel.
    ✅ = pass
    ❌ = fail
    """
    if payload.user_id == bot.user.id:
        return

    if payload.channel_id != QUIZ_REVIEW_CHANNEL_ID:
        return

    emoji = str(payload.emoji)
    if emoji not in ("✅", "❌"):
        return

    guild = bot.get_guild(payload.guild_id)
    if guild is None:
        return

    member = guild.get_member(payload.user_id)
    if member is None:
        try:
            member = await guild.fetch_member(payload.user_id)
        except Exception:
            return

    if not has_any_role(member, QUIZ_REVIEWER_ROLE_IDS):
        # Remove unauthorized reaction
        channel = bot.get_channel(payload.channel_id)
        if isinstance(channel, discord.TextChannel):
            try:
                msg = await channel.fetch_message(payload.message_id)
                await msg.remove_reaction(payload.emoji, member)
            except Exception:
                pass
        return

    channel = bot.get_channel(payload.channel_id)
    if not isinstance(channel, discord.TextChannel):
        return

    try:
        message = await channel.fetch_message(payload.message_id)
    except Exception:
        return

    if not message.embeds:
        return
    embed = message.embeds[0]

    # We encode the user id in the footer like "User ID: 123456789"
    if not embed.footer or not embed.footer.text:
        return

    footer_text = embed.footer.text
    if "User ID:" not in footer_text:
        return

    try:
        user_id_str = footer_text.split("User ID:")[-1].strip()
        target_user_id = int(user_id_str)
    except ValueError:
        return

    # Apply result
    passed = emoji == "✅"
    await set_quiz_passed(target_user_id, passed)

    target_user = guild.get_member(target_user_id)
    status_str = "PASSED" if passed else "FAILED"

    try:
        if passed:
            review_embed = create_styled_embed(
                "Quiz Approved",
                f"<@{target_user_id}> · reviewed by {member.mention}\n"
                f"**Result:** Passed",
                UIStyle.COLOR_SUCCESS
            )
        else:
            review_embed = create_styled_embed(
                "Quiz Denied",
                f"<@{target_user_id}> · reviewed by {member.mention}\n"
                f"**Result:** Failed — retake available.",
                UIStyle.COLOR_ERROR
            )
        await message.reply(embed=review_embed)
    except Exception:
        pass

    if target_user:
        try:
            dm = await target_user.create_dm()
            if passed:
                dm_embed = create_styled_embed(
                    "Quiz Passed",
                    f"Reviewed by {member.mention}. Your quiz has been approved.",
                    UIStyle.COLOR_SUCCESS
                )
            else:
                dm_embed = create_styled_embed(
                    "Quiz Failed",
                    f"Reviewed by {member.mention}. You may retake via `!menu` → Quiz.",
                    UIStyle.COLOR_WARNING
                )
            await dm.send(embed=dm_embed)
        except Exception:
            pass


# =========================
# COMMANDS
# =========================

@bot.command(name="menu")
async def menu_command(ctx: commands.Context):
    """
    !menu or ?menu
    Opens the main interactive menu with all bot features.
    """
    if not isinstance(ctx.author, discord.Member):
        await ctx.send("This command must be used in a server.")
        return
    
    is_officer_user = is_officer(ctx.author)
    view = MainMenuView(ctx)
    embed = create_main_menu_embed(ctx.author, is_officer_user)
    
    message = await ctx.send(embed=embed, view=view)
    view.message = message


@bot.command(name="help")
async def help_command(ctx: commands.Context):
    """
    !help or ?help
    Shows comprehensive help information.
    """
    embed = create_help_embed()
    await ctx.send(embed=embed)


@bot.command(name="stats")
async def stats_command(ctx: commands.Context, member: Optional[discord.Member] = None):
    """
    !stats [@member]
    Alias for !progress - shows user statistics and progress.
    """
    await progress_command(ctx, member)














@bot.command(name="progress")
async def progress_command(
    ctx: commands.Context,
    member: Optional[discord.Member] = None,
):
    """
    !progress [@member]
    Shows attendance / duel / quiz stats with enhanced UI and progress bars
    against DEFAULT_REQUIREMENTS.
    """
    if member is None:
        if isinstance(ctx.author, discord.Member):
            member = ctx.author
        else:
            embed = create_styled_embed(
                "Member Required",
                "Specify a member when using this command outside a server.",
                UIStyle.COLOR_ERROR
            )
            await ctx.send(embed=embed)
            return

    loading_msg = await ctx.send(
        embed=create_styled_embed(
            "Progress",
            f"Loading {member.mention}…",
            UIStyle.COLOR_NEUTRAL
        )
    )

    stats = await get_user_stats(member.id)
    embed = create_progress_embed(member, stats)

    await check_promotion_eligible(member, stats, ctx.guild)

    await loading_msg.edit(embed=embed)


# =========================
# MAIN ENTRY
# =========================

async def main():
    await init_db()

    if not DISCORD_TOKEN:
        raise RuntimeError("DISCORD_TOKEN environment variable not set.")

    await bot.start(DISCORD_TOKEN)


if __name__ == "__main__":
    asyncio.run(main())