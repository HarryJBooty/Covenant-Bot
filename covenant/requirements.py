"""Event types and promotion requirements.

The requirements are PLACEHOLDERS: the real numbers have not been decided. While ACTIVE is False,
/progress marks them as placeholders and nobody is ever put forward for promotion.
"""

from dataclasses import dataclass

from .ranks import PROMOTION_LADDER, next_rank

ACTIVE = False

EVENT_TYPES: dict[str, str] = {
    "raid": "Raid",
    "defense": "Defense",
    "scrim": "Scrim",
    "training": "Training",
    "gamenight": "Game Night",
    "recruitment": "Recruitment",
    "other": "Other",
}
WARFARE_TYPES = ("raid", "defense", "scrim")
RESULTS: dict[str, str] = {"win": "Victory", "loss": "Defeat", "draw": "Draw"}


@dataclass(frozen=True)
class Requirement:
    """What is needed at the current rank, counted since reaching it."""

    events: int = 5
    warfare: int = 2
    trainings: int = 1
    days: int = 7


# Keyed by the rank being promoted FROM.
REQUIREMENTS: dict[int, Requirement] = {n: Requirement() for n in PROMOTION_LADDER if next_rank(n)}


@dataclass(frozen=True)
class Stats:
    events: int = 0
    warfare: int = 0
    trainings: int = 0
    days: int = 0


def meets(stats: Stats, need: Requirement) -> bool:
    return (
        stats.events >= need.events
        and stats.warfare >= need.warfare
        and stats.trainings >= need.trainings
        and stats.days >= need.days
    )
