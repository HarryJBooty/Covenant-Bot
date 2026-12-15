"""Matching existing Discord members to Roblox accounts by name, for /setup import.

A name is not proof of who someone is, so a match only counts when their Discord rank role agrees with
their Roblox rank, and never for ranks that carry bot permissions.
"""

import re
from collections import Counter
from collections.abc import Collection, Iterable
from dataclasses import dataclass, field

from .ranks import RANKS, Tier, rank_name
from .roblox import GroupMember

# Words from nicknames such as "Major HB_lnsurgent" that must not be mistaken for a username.
RANK_WORDS = {word.lower() for rank in RANKS.values() for word in rank.name.split()}


@dataclass(frozen=True)
class Candidate:
    """An unlinked Discord member."""

    discord_id: int
    tag: str  # their unique Discord name, for the report
    names: tuple[str, ...]  # best first: server nickname, display name, Discord name
    ranks: frozenset[int]  # group ranks whose Discord role they hold


@dataclass(frozen=True)
class Match:
    candidate: Candidate
    account: GroupMember


@dataclass
class ImportPlan:
    matches: list[Match] = field(default_factory=list)
    doubtful: list[tuple[Candidate, str]] = field(default_factory=list)
    unmatched: list[Candidate] = field(default_factory=list)


def usernames_in(name: str) -> list[str]:
    words = re.findall(r"[A-Za-z0-9_]{3,20}", name)
    return [w.lower() for w in words if w.lower() not in RANK_WORDS]


def plan_import(
    candidates: Iterable[Candidate], group: Iterable[GroupMember], linked: Collection[int]
) -> ImportPlan:
    """Decide who can safely be linked. `linked` is the Roblox ids that already belong to someone."""
    by_name = {member.name.lower(): member for member in group}
    plan = ImportPlan()
    found: list[Match] = []
    for candidate in candidates:
        for name in candidate.names:
            accounts = {by_name[w] for w in usernames_in(name) if w in by_name}
            if accounts:
                break
        else:
            plan.unmatched.append(candidate)
            continue
        if len(accounts) > 1:
            names = ", ".join(sorted(a.name for a in accounts))
            plan.doubtful.append((candidate, f"could be any of {names}"))
            continue
        found.append(Match(candidate, accounts.pop()))

    claims = Counter(match.account.id for match in found)
    for match in found:
        candidate, account = match.candidate, match.account
        if account.id in linked:
            reason = f"{account.name} is already linked to someone else"
        elif claims[account.id] > 1:
            reason = f"several people match {account.name}"
        elif account.rank == 0:
            reason = f"{account.name} has no rank in the group yet"
        elif account.rank >= Tier.OFFICER:
            reason = f"{account.name} is {rank_name(account.rank)}, and officers must verify themselves"
        elif max(candidate.ranks, default=0) != account.rank:
            held = rank_name(max(candidate.ranks)) if candidate.ranks else "no rank role"
            reason = f"{account.name} is {rank_name(account.rank)} on Roblox but has {held} here"
        else:
            plan.matches.append(match)
            continue
        plan.doubtful.append((candidate, reason))
    return plan


def report(plan: ImportPlan) -> str:
    """The full preview, as a text file."""
    lines = [f"WILL BE LINKED ({len(plan.matches)})"]
    lines += [f"  {m.candidate.tag} -> {m.account.name} ({rank_name(m.account.rank)})" for m in plan.matches]
    lines += ["", f"DOUBTFUL, WILL BE LEFT ALONE ({len(plan.doubtful)})"]
    lines += [f"  {c.tag}: {reason}" for c, reason in plan.doubtful]
    lines += ["", f"NO MATCH IN THE GROUP ({len(plan.unmatched)})"]
    lines += [f"  {c.tag} ({c.names[0]})" for c in plan.unmatched]
    return "\n".join(lines) + "\n"
