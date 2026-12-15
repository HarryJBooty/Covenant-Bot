"""What the bot actually does, shared by slash commands, buttons, the game API and the sync loop."""

import asyncio
import logging
from collections import defaultdict
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass, field

import discord

from . import requirements, ui
from .importer import Candidate, ImportPlan, Match, plan_import
from .db import Database
from .ranks import (
    DIVISIONS,
    GROUP_ROLES,
    INQUISITION_GROUP_ID,
    RANKS,
    STARTING_RANK,
    Tier,
    next_rank,
    nickname,
    normalise,
    rank_name,
    tier_for,
)
from .roblox import GroupRanker, Membership, RobloxClient, RobloxError

log = logging.getLogger(__name__)

CHANNELS = {
    "events": "Event logs",
    "promotions": "Promotion reviews",
    "audit": "Staff log",
    "inquisition": "Background checks",
}
DEFAULT_CHANNELS = {"inquisition": 1444884464504274986}


class ServiceError(Exception):
    """Something the user should be told about, in words they can act on."""


@dataclass
class RoleMap:
    ranks: dict[int, discord.Role] = field(default_factory=dict)
    divisions: dict[int, discord.Role] = field(default_factory=dict)
    # Lowest rank that gets it -> role, such as NCO for Major and above.
    groups: dict[int, discord.Role] = field(default_factory=dict)
    missing: list[str] = field(default_factory=list)


@dataclass
class SyncReport:
    rank: int
    username: str
    nickname: str
    divisions: list[str]
    # ranked, pending (a background check), denied (one), or outside the group
    state: str = "ranked"
    changes: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def plan_roles(
    current: Collection[int],
    membership: Membership,
    rank_roles: Mapping[int, int],
    division_roles: Mapping[int, int],
    group_roles: Mapping[int, int] = {},
) -> tuple[set[int], set[int]]:
    """(role ids to add, role ids to remove). Only roles in the maps are ever touched."""
    wanted = {role for group, role in division_roles.items() if group in membership.groups}
    if membership.pending:
        wanted = set()  # nothing at all until their background check is done
    if membership.rank in rank_roles:
        wanted.add(rank_roles[membership.rank])
    managed = set(rank_roles.values()) | set(division_roles.values())
    # If the role for their rank has not been set up, keep what they have instead of stripping it.
    if membership.rank and membership.rank not in rank_roles:
        managed -= set(rank_roles.values())
    wanted |= {role for lowest, role in group_roles.items() if membership.rank >= lowest}
    managed |= set(group_roles.values())
    held = set(current)
    return wanted - held, (managed & held) - wanted


class Service:
    def __init__(
        self,
        db: Database,
        roblox: RobloxClient,
        ranker: GroupRanker,
        get_guild: Callable[[], discord.Guild | None],
    ):
        self.db = db
        self.roblox = roblox
        self.ranker = ranker
        self.get_guild = get_guild
        self.settings: dict = {}
        self._locks: dict[int, asyncio.Lock] = defaultdict(asyncio.Lock)
        self._tasks: set[asyncio.Task] = set()
        self._importing = False
        self._posting: set[int] = set()

    # --- settings ---------------------------------------------------------------------------------

    async def load_settings(self) -> None:
        self.settings = await self.db.settings()

    async def set_setting(self, key: str, value) -> None:
        await self.db.set_setting(key, value)
        self.settings[key] = value

    def channel(self, kind: str) -> discord.TextChannel | None:
        guild = self.get_guild()
        channel_id = self.settings.get(f"channel_{kind}", DEFAULT_CHANNELS.get(kind, 0))
        channel = guild and guild.get_channel(channel_id)
        return channel if isinstance(channel, discord.TextChannel) else None

    async def post(self, kind: str, view: discord.ui.LayoutView) -> None:
        channel = self.channel(kind)
        if channel is None:
            return
        try:
            await channel.send(view=view)
        except discord.HTTPException as error:
            log.warning("Could not post to the %s channel: %s", kind, error)

    async def audit(self, actor: int | None, action: str, detail: str) -> None:
        await self.db.audit(actor, action, detail)
        await self.post("audit", ui.audit(actor, action, detail))

    def spawn(self, coroutine) -> None:
        """Run something in the background, keeping a reference and logging failures."""

        async def guarded():
            try:
                await coroutine
            except Exception:
                log.exception("Background task failed")

        task = asyncio.create_task(guarded())
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    # --- permissions ------------------------------------------------------------------------------

    async def tier(self, member: discord.Member) -> Tier:
        if member.guild_permissions.administrator:
            return Tier.LEAD_COMMAND
        row = await self.db.member_by_discord(member.id)
        return tier_for(row["rank"] if row else 0)

    # --- roles ------------------------------------------------------------------------------------

    def role_map(self, guild: discord.Guild) -> RoleMap:
        """Find each rank's and division's role: the one chosen in /setup, or else by its name."""
        by_name: dict[str, list[discord.Role]] = defaultdict(list)
        for role in guild.roles:
            if not role.is_default() and not role.managed and (key := normalise(role.name)):
                by_name[key].append(role)

        def find(chosen: int | None, names: Collection[str]) -> discord.Role | None:
            if chosen and (role := guild.get_role(chosen)):
                return role
            for name in names:
                matches = by_name.get(normalise(name), [])
                if len(matches) == 1:  # two roles with one name is a guess we should not make
                    return matches[0]
            return None

        result = RoleMap()
        chosen_ranks = self.settings.get("rank_roles", {})
        for number, rank in RANKS.items():
            if role := find(chosen_ranks.get(str(number)), (rank.name,)):
                result.ranks[number] = role
            else:
                result.missing.append(rank.name)
        chosen_divisions = self.settings.get("division_roles", {})
        for group_id, division in DIVISIONS.items():
            if role := find(chosen_divisions.get(str(group_id)), (division.name, *division.aliases)):
                result.divisions[group_id] = role
            else:
                result.missing.append(division.name)
        # Never matched by name alone: these can carry staff permissions, so someone confirms them.
        chosen_groups = self.settings.get("group_roles", {})
        for lowest in GROUP_ROLES:
            if role := guild.get_role(chosen_groups.get(str(lowest), 0)):
                result.groups[lowest] = role
        return result

    async def _find_member(self, discord_id: int) -> discord.Member | None:
        guild = self.get_guild()
        if guild is None:
            return None
        if member := guild.get_member(discord_id):
            return member
        try:
            return await guild.fetch_member(discord_id)
        except discord.HTTPException:
            return None

    async def sync(self, discord_id: int, username: str | None = None) -> SyncReport:
        """Bring one person's roles and nickname in line with Roblox.

        Raises RobloxError, having changed nothing, if Roblox cannot be reached.
        """
        async with self._locks[discord_id]:
            row = await self.db.member_by_discord(discord_id)
            if row is None:
                raise ServiceError("That person hasn't verified yet. They can use `/verify`.")
            roblox_id = row["roblox_id"]
            actual = await self.roblox.membership(roblox_id)
            if username is None:
                user = (await self.roblox.users_by_id([roblox_id])).get(roblox_id)
                username = user.name if user else row["username"]
            if username != row["username"]:
                await self.db.upsert_members({roblox_id: username})
            membership, state, finished = await self._settle_check(roblox_id, actual)
            await self.db.set_rank(roblox_id, membership.rank)

            report = SyncReport(
                rank=membership.rank,
                username=username,
                nickname=nickname(membership.rank, username),
                divisions=[]
                if membership.pending
                else [d.name for g, d in DIVISIONS.items() if g in membership.groups],
                state=state,
            )
            member = await self._find_member(discord_id)
            if member is None:
                report.warnings.append("They aren't in the Discord server.")
            else:
                await self._apply(member, membership, report)

        if finished:
            self.spawn(self.redraw_check(finished))
        if row["rank"] is not None and row["rank"] != membership.rank:
            await self.audit(
                None,
                "Rank changed",
                f"**{ui.esc(username)}**: {rank_name(row['rank'])} → {rank_name(membership.rank)}",
            )
        return report

    async def _apply(self, member: discord.Member, membership: Membership, report: SyncReport) -> None:
        guild = member.guild
        roles = self.role_map(guild)
        if membership.rank and membership.rank not in roles.ranks:
            report.warnings.append(f"No Discord role is set up for {rank_name(membership.rank)}.")
        add, remove = plan_roles(
            {r.id for r in member.roles},
            membership,
            {n: r.id for n, r in roles.ranks.items()},
            {g: r.id for g, r in roles.divisions.items()},
            {n: r.id for n, r in roles.groups.items()},
        )
        for ids, verb, change in ((add, "Added", member.add_roles), (remove, "Removed", member.remove_roles)):
            usable = []
            for role in (guild.get_role(i) for i in ids):
                if role and role < guild.me.top_role:
                    usable.append(role)
                elif role:
                    report.warnings.append(f"My role needs to be above **{ui.esc(role.name)}**.")
            if usable:
                try:
                    await change(*usable, reason="Roblox rank sync")
                    report.changes += [f"{verb} {ui.esc(r.name)}" for r in usable]
                except discord.HTTPException:
                    report.warnings.append("Discord wouldn't let me change roles. I need **Manage Roles**.")

        if member.display_name != report.nickname:
            if member.id == guild.owner_id:
                report.warnings.append("Discord doesn't let bots rename the server owner.")
                return
            try:
                await member.edit(nick=report.nickname, reason="Roblox rank sync")
                report.changes.append(f"Nickname set to {ui.esc(report.nickname)}")
            except discord.HTTPException:
                report.warnings.append(
                    "I couldn't set the nickname. I need **Manage Nicknames** and a role above theirs."
                )

    async def clear_roles(self, discord_id: int) -> None:
        """Remove every rank and division role, after someone is unlinked."""
        member = await self._find_member(discord_id)
        if member is None:
            return
        roles = self.role_map(member.guild)
        managed = {r.id for r in (*roles.ranks.values(), *roles.divisions.values(), *roles.groups.values())}
        remove = [r for r in member.roles if r.id in managed and r < member.guild.me.top_role]
        try:
            if remove:
                await member.remove_roles(*remove, reason="Roblox account unlinked")
            if member.nick and member.id != member.guild.owner_id:
                await member.edit(nick=None, reason="Roblox account unlinked")
        except discord.HTTPException as error:
            log.warning("Could not clear roles for %s: %s", discord_id, error)

    async def sync_all(self) -> tuple[int, int]:
        """Sync every linked member in the server. Returns (synced, failed)."""
        guild = self.get_guild()
        if guild is None:
            return 0, 0
        rows = [r for r in await self.db.linked_members() if guild.get_member(r["discord_id"])]
        try:
            users = await self.roblox.users_by_id([r["roblox_id"] for r in rows])
        except RobloxError as error:
            log.warning("Sync skipped, Roblox is unavailable: %s", error)
            return 0, len(rows)
        synced = failed = 0
        for row in rows:
            try:
                user = users.get(row["roblox_id"])
                await self.sync(row["discord_id"], user.name if user else row["username"])
                await self.check_promotion(row["roblox_id"])
                synced += 1
            except (RobloxError, ServiceError) as error:
                log.warning("Could not sync %s: %s", row["username"], error)
                failed += 1
            except Exception:
                log.exception("Could not sync %s", row["username"])
                failed += 1
            await asyncio.sleep(0.3)  # stay well inside Roblox's and Discord's limits
        return synced, failed

    # --- linking ----------------------------------------------------------------------------------

    async def link(
        self, discord_id: int, roblox_id: int, username: str, method: str, actor: int | None = None
    ) -> SyncReport | None:
        """Link and sync. None means the link was saved but Roblox was down, so roles come later."""
        previous = await self.db.link(discord_id, roblox_id, username, method)
        if previous:
            await self.clear_roles(previous)
        await self.audit(
            actor, "Account linked", f"<@{discord_id}> is **{ui.esc(username)}** (by {method})"
        )
        try:
            return await self.sync(discord_id, username)
        except RobloxError as error:
            log.warning("Linked %s but could not sync: %s", username, error)
            return None

    async def preview_import(self) -> ImportPlan:
        """Match unverified members to accounts in the group by name. Changes nothing."""
        guild = self.get_guild()
        if guild is None:
            raise ServiceError("I can't see the server right now. Try again in a minute.")
        group = await self.roblox.group_members()
        rows = await self.db.linked_members()
        linked_here = {r["discord_id"] for r in rows}
        number_of = {role.id: number for number, role in self.role_map(guild).ranks.items()}
        candidates = [
            Candidate(
                m.id,
                str(m),
                tuple(n for n in (m.nick, m.global_name, m.name) if n),
                frozenset(number_of[r.id] for r in m.roles if r.id in number_of),
            )
            for m in guild.members
            if not m.bot and m.id not in linked_here
        ]
        return plan_import(candidates, group, {r["roblox_id"] for r in rows})

    async def run_import(self, matches: list[Match], actor: int) -> tuple[int, int, int]:
        """Link and sync approved matches. Returns (linked, skipped, linked but not synced yet)."""
        if self._importing:
            raise ServiceError("An import is already running.")
        self._importing = True
        linked = skipped = waiting = 0
        try:
            for match in matches:
                discord_id, account = match.candidate.discord_id, match.account
                try:
                    # The preview may be minutes old, and ranks decide who may be linked this way.
                    rank = (await self.roblox.membership(account.id)).rank
                except RobloxError:
                    skipped += 1
                    continue
                if rank != account.rank or not await self.db.link_if_free(
                    discord_id, account.id, account.name, "import"
                ):
                    skipped += 1
                    continue
                linked += 1
                await self.db.audit(actor, "Account linked", f"{discord_id} is {account.name} (by import)")
                try:
                    await self.sync(discord_id, account.name)
                except (RobloxError, ServiceError) as error:
                    log.warning("Imported %s but could not sync: %s", account.name, error)
                    waiting += 1
                await asyncio.sleep(0.5)
        finally:
            self._importing = False
            await self.audit(actor, "Members imported", f"{linked} linked by name, {skipped} skipped.")
        return linked, skipped, waiting

    # --- background checks ------------------------------------------------------------------------

    def inquisition_role(self) -> discord.Role | None:
        guild = self.get_guild()
        return self.role_map(guild).divisions.get(INQUISITION_GROUP_ID) if guild else None

    async def may_review_checks(self, member: discord.Member) -> bool:
        role = self.inquisition_role()
        return (role is not None and role in member.roles) or await self.tier(member) >= Tier.HIGH_COMMAND

    async def _settle_check(
        self, roblox_id: int, membership: Membership
    ) -> tuple[Membership, str, int | None]:
        """Work out where someone stands with their background check.

        Returns (the membership to act on, their state, a check that has just finished).
        """
        if not membership.pending:
            # Ranking someone in the group is the final word, whether or not Approve was pressed.
            outcome = "ranked" if membership.rank else "left"
            finished = await self.db.close_check(roblox_id, outcome)
            return membership, "ranked" if membership.rank else "outside", finished
        check = await self.db.open_check(roblox_id)
        if check["status"] == "approved":
            return Membership(STARTING_RANK, membership.groups), "ranked", None
        if check["status"] == "denied":
            return membership, "denied", None
        if check["message_id"] is None:  # new, or it could not be posted last time
            self.spawn(self._post_check(check["id"]))
        return membership, "pending", None

    async def _post_check(self, check_id: int) -> None:
        channel = self.channel("inquisition")
        if channel is None:
            log.warning("Background check %d is waiting: I can't see the Inquisition channel", check_id)
            return
        if check_id in self._posting:
            return
        self._posting.add(check_id)
        try:
            row = await self.db.check(check_id)
            if row["status"] != "pending" or row["message_id"]:
                return
            facts = ui.account_facts(await self.roblox.account_facts(row["roblox_id"]))
            role = self.inquisition_role()
            message = await channel.send(
                view=ui.background_check({**row, "facts": facts}, role.id if role else None),
                allowed_mentions=discord.AllowedMentions(
                    everyone=False, users=False, roles=[role] if role else False
                ),
            )
            await self.db.set_check_message(check_id, facts, channel.id, message.id)
        except discord.HTTPException as error:
            log.warning("Could not post background check %d: %s", check_id, error)
        finally:
            self._posting.discard(check_id)

    async def redraw_check(self, check_id: int) -> None:
        row = await self.db.check(check_id)
        guild = self.get_guild()
        channel = guild.get_channel(row["channel_id"]) if guild and row["channel_id"] else None
        if channel is None:
            return
        try:
            await channel.get_partial_message(row["message_id"]).edit(view=ui.background_check(row))
        except discord.HTTPException as error:
            log.warning("Could not update background check %d: %s", check_id, error)

    async def review_check(
        self, check_id: int, approve: bool, reviewer: discord.Member, reason: str | None = None
    ) -> discord.ui.LayoutView:
        """Record a decision and act on it. Returns the private reply for the reviewer."""
        if not await self.may_review_checks(reviewer):
            raise ServiceError("Only the Inquisition and High Command can do this.")
        row = await self.db.check(check_id)
        if row is None:
            raise ServiceError("That background check no longer exists.")
        if row["discord_id"] == reviewer.id:
            raise ServiceError("You can't review your own background check.")
        if not await self.db.review_check(check_id, approve, reviewer.id, reason):
            raise ServiceError("That background check has already been dealt with.")
        name = ui.esc(row["username"])
        await self.audit(
            reviewer.id,
            "Background check passed" if approve else "Background check failed",
            f"**{name}**" + (f"\n{ui.esc(reason)}" if reason else ""),
        )
        if not approve:
            await self.redraw_check(check_id)
            return ui.ok("Denied", f"**{name}** won't get any roles. They haven't been told.")

        report = None
        if row["discord_id"]:
            try:
                report = await self.sync(row["discord_id"])
            except (RobloxError, ServiceError) as error:
                log.warning("Approved %s but could not sync: %s", row["username"], error)
        await self.redraw_check(check_id)
        if report is None:
            return ui.ok("Approved", "I couldn't update their roles just now, so I'll keep trying.")
        if (await self.db.check(check_id))["status"] == "closed":
            return ui.synced("Approved", report)
        return ui.card(
            "Approved, but they aren't ranked yet",
            f"**{name}** has no rank in the Roblox group, so I've given them **Species Minor III** for now.",
            f"⚠️ **Remember to rank them in the [Roblox group]({ui.GROUP_URL}).**",
            "**Needs attention**\n" + ui.bullets(report.warnings) if report.warnings else None,
            colour=ui.AMBER,
            footer="Only just ranked them? Roblox can take a moment to catch up, and I'll check again.",
        )

    async def announce_verified(
        self, discord_id: int, channel_id: int | None, username: str, state: str
    ) -> None:
        """Tell someone their code worked, where they used /verify or else by DM."""
        view = ui.verified(discord_id, username, state)
        mentions = discord.AllowedMentions(
            everyone=False, roles=False, users=[discord.Object(discord_id)]
        )
        guild = self.get_guild()
        channel = guild.get_channel_or_thread(channel_id) if guild and channel_id else None
        try:
            if channel is not None:
                await channel.send(view=view, allowed_mentions=mentions)
                return
        except discord.HTTPException as error:
            log.warning("Could not announce a verification in channel %s: %s", channel_id, error)
        member = await self._find_member(discord_id)
        if member:
            try:
                await member.send(view=view)
            except discord.HTTPException:
                log.info("Could not DM %s about their verification", discord_id)

    # --- events -----------------------------------------------------------------------------------

    async def record_event(
        self,
        *,
        type: str,
        host_id: int,
        attendees: set[int],
        cohost_id: int | None = None,
        result: str | None = None,
        notes: str | None = None,
        source: str,
        request_id: str | None = None,
    ) -> tuple[int, bool, int]:
        """Returns (event id, whether it is new, number of attendees). Hosts count as attending."""
        if cohost_id == host_id:
            cohost_id = None
        everyone = {*attendees, host_id, *([cohost_id] if cohost_id else [])}
        found = await self.roblox.users_by_id(sorted(everyone))
        if host_id not in found or (cohost_id and cohost_id not in found):
            raise ServiceError("Roblox doesn't recognise the host or co-host.")
        event_id, new = await self.db.log_event(
            type=type,
            users={i: u.name for i, u in found.items()},
            host_id=host_id,
            cohost_id=cohost_id,
            attendees=set(found),
            result=result,
            notes=notes,
            source=source,
            request_id=request_id,
        )
        if new:
            self.spawn(self._after_event(event_id, set(found)))
        return event_id, new, len(found)

    async def _after_event(self, event_id: int, attendees: set[int]) -> None:
        event = await self.db.event(event_id)
        people = await self.db.event_attendees(event_id)
        await self.post("events", ui.event(event, people))
        for roblox_id in attendees:
            await self.check_promotion(roblox_id)

    async def void_event(self, event_id: int, actor: int) -> None:
        if await self.db.event(event_id) is None:
            raise ServiceError(f"There's no event #{event_id}.")
        if not await self.db.void_event(event_id, actor):
            raise ServiceError(f"Event #{event_id} is already voided.")
        await self.audit(actor, "Event voided", f"Event #{event_id} no longer counts for anyone.")

    # --- promotions -------------------------------------------------------------------------------

    async def check_promotion(self, roblox_id: int) -> None:
        """Put someone forward for review if they now meet their rank's requirements."""
        if not requirements.ACTIVE:
            return
        row = await self.db.member(roblox_id)
        if row is None or row["discord_id"] is None:
            return
        target = next_rank(row["rank"])
        need = requirements.REQUIREMENTS.get(row["rank"])
        if target is None or need is None:
            return
        stats = await self.db.stats(roblox_id, since_rank=True)
        if not requirements.meets(stats, need):
            return
        promotion_id = await self.db.open_promotion(roblox_id, row["rank"], target)
        if promotion_id:
            await self.post("promotions", ui.promotion(await self.db.promotion(promotion_id), stats, need))

    async def review_promotion(self, promotion_id: int, approve: bool, actor: int) -> str:
        promotion = await self.db.promotion(promotion_id)
        if promotion is None:
            raise ServiceError("That promotion no longer exists.")
        if not await self.db.review_promotion(promotion_id, "approved" if approve else "denied", actor):
            raise ServiceError("That promotion has already been dealt with.")
        name, target = promotion["username"], rank_name(promotion["to_rank"])
        if not approve:
            await self.audit(actor, "Promotion denied", f"**{ui.esc(name)}** to {target}")
            return f"Denied by <@{actor}>"
        if self.ranker.enabled:
            try:
                await self.ranker.change_rank(
                    promotion["roblox_id"], promotion["from_rank"], promotion["to_rank"]
                )
            except RobloxError as error:
                await self.db.reopen_promotion(promotion_id)
                raise ServiceError(f"Roblox didn't accept the rank change: {error}") from error
            outcome = f"Approved by <@{actor}> and ranked to {target}"
        else:
            outcome = f"Approved by <@{actor}>. **Now set their rank to {target} in the Roblox group.**"
        await self.audit(actor, "Promotion approved", f"**{ui.esc(name)}** to {target}")
        if self.ranker.enabled and promotion["discord_id"]:
            self.spawn(self.sync(promotion["discord_id"]))
        return outcome
