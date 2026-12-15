"""The group's ranks and divisions, and how they map to nicknames and Discord roles."""

import re
import unicodedata
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from enum import IntEnum

MAIN_GROUP_ID = 16389801
# The basic "Member" role everyone gets on joining. Roblox numbers it 1, the same as Species Minor III, so
# it has to be told apart by id. Someone with nothing else is waiting for their background check.
BASE_ROLE_ID = 12884901889
NICKNAME_LIMIT = 32


class Tier(IntEnum):
    """What someone may do with the bot. Values are the lowest group rank in the tier."""

    MEMBER = 0
    OFFICER = 17
    HIGH_COMMAND = 19
    LEAD_COMMAND = 22

    @property
    def label(self) -> str:
        return self.name.replace("_", " ").title()


@dataclass(frozen=True)
class Rank:
    number: int
    name: str  # as on Roblox
    prefix: str  # in nicknames
    short: str = ""  # used only when the full prefix would go over Discord's limit


def _species(number: int, tier: str, level: str) -> Rank:
    return Rank(number, f"Species {tier} {level}", tier)


# Divider ranks (4, 8, 12, 16, 21, 252) are left out on purpose: the bot never treats them as a rank.
RANKS: dict[int, Rank] = {
    r.number: r
    for r in (
        _species(1, "Minor", "III"),
        _species(2, "Minor", "II"),
        _species(3, "Minor", "I"),
        _species(5, "Warrior", "III"),
        _species(6, "Warrior", "II"),
        _species(7, "Warrior", "I"),
        _species(9, "Major", "III"),
        _species(10, "Major", "II"),
        _species(11, "Major", "I"),
        _species(13, "Ultra", "III"),
        _species(14, "Ultra", "II"),
        _species(15, "Ultra", "I"),
        Rank(17, "Officer", "Officer"),
        Rank(18, "Commander", "Commander"),
        Rank(19, "General", "General"),
        Rank(20, "Field Marshal", "Field Marshal", "Marshal"),
        Rank(22, "Supreme Commander", "Supreme Commander", "Supreme"),
        Rank(23, "Arbiter", "Arbiter"),
        Rank(24, "Kaidon", "Kaidon"),
        Rank(25, "Deacon", "Deacon"),
        Rank(254, "Prophet", "Prophet"),
        Rank(255, "Imperial Admiral", "Imperial Admiral", "Admiral"),
    )
}

# Ranks earned through requirements. Officer and above are chosen by hand.
# Held by someone whose background check is approved before they have been ranked on Roblox.
STARTING_RANK = 1
INQUISITION_GROUP_ID = 33081203

PROMOTION_LADDER: tuple[int, ...] = (1, 2, 3, 5, 6, 7, 9, 10, 11, 13, 14, 15)


@dataclass(frozen=True)
class Division:
    group_id: int
    name: str
    aliases: tuple[str, ...]  # other names its Discord role might have


DIVISIONS: dict[int, Division] = {
    d.group_id: d
    for d in (
        Division(32448744, "Navy Rangers", ("Navy Ranger", "Rangers", "Ranger")),
        Division(32419815, "Covenant Honor Guard", ("Honor Guard", "Honour Guard")),
        Division(33081203, "Covenant Inquisition", ("Inquisition",)),
        Division(32448521, "Covenant Special Operations", ("Special Operations", "Spec Ops")),
        Division(33896675, "Covenant High Council", ("High Council",)),
        Division(33117718, "Zealot Order", ("Zealots", "Zealot")),
        Division(934881737, "Ministry of Divine Ingenuity", ("Divine Ingenuity", "Ministry")),
    )
}


@dataclass(frozen=True)
class GroupRole:
    """A Discord role shared by everyone at or above a rank."""

    name: str
    who: str
    # Tried in order against role names with everything but letters and digits removed.
    patterns: tuple[str, ...]


GROUP_ROLES: dict[int, GroupRole] = {
    1: GroupRole("Covenant", "everyone with a rank", (r"(the)?covenant(members?|empire)?", r".*covenant.*")),
    9: GroupRole("NCO", "Major and above", (r"(the)?ncos?(corps)?", r".*noncommi.*", r"nco.*|.*ncos?")),
    17: GroupRole("Officer Corps", "Officer and above", (r".*officers?corps?.*", r".*officers?.*")),
    19: GroupRole("Command", "General and above", (r"(the)?(covenant)?command(staff)?", r".*hicom.*", r".*command")),
    22: GroupRole("High Command", "Lead Command", (r".*highcommand.*", r".*leadcommand.*")),
}


def guess_group_roles(names: Mapping[int, str]) -> dict[int, int]:
    """Suggest a role for each group role, from {role id: role name}. Ambiguous ones are left out.

    These are only ever suggestions for a person to confirm.
    """
    # NFKC turns the decorative letters people use in role names back into plain ones.
    left = {i: normalise(unicodedata.normalize("NFKC", name)) for i, name in names.items()}
    found: dict[int, int] = {}
    for number in (22, 19, 17, 9, 1):  # most specific first, so High Command isn't taken for Command
        for pattern in GROUP_ROLES[number].patterns:
            matches = [i for i, name in left.items() if re.fullmatch(pattern, name)]
            if len(matches) == 1:
                found[number] = matches[0]
                del left[matches[0]]
            if matches:
                break
    return found


def highest_rank(numbers: Iterable[int]) -> int:
    """The highest real rank someone holds, ignoring dividers. 0 means they have none."""
    return max((n for n in numbers if n in RANKS), default=0)


def next_rank(number: int | None) -> int | None:
    if number not in PROMOTION_LADDER:
        return None
    index = PROMOTION_LADDER.index(number) + 1
    return PROMOTION_LADDER[index] if index < len(PROMOTION_LADDER) else None


def rank_name(number: int | None) -> str:
    rank = RANKS.get(number or 0)
    return rank.name if rank else "No group rank"


def tier_for(number: int | None) -> Tier:
    return max(t for t in Tier if (number or 0) >= t)


def nickname(rank_number: int, username: str) -> str:
    rank = RANKS.get(rank_number)
    if rank:
        for prefix in (rank.prefix, rank.short):
            if prefix and len(full := f"{prefix} {username}") <= NICKNAME_LIMIT:
                return full
    return username[:NICKNAME_LIMIT]


def normalise(role_name: str) -> str:
    """'[ SPECIES MAJOR III ]' and 'Species Major III' both become 'speciesmajoriii'."""
    return re.sub(r"[^a-z0-9]", "", role_name.lower())
