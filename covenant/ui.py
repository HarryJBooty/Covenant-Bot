"""Every card the bot sends, built with Discord's layout components so they share one look."""

from collections.abc import Iterable, Sequence

import discord
from discord import ui

from .ranks import next_rank, rank_name
from .requirements import ACTIVE, EVENT_TYPES, RESULTS, Requirement, Stats

PURPLE = 0x7A3CFF
PLASMA = 0x35C9FF
GREEN = 0x3DDC97
AMBER = 0xFFB020
RED = 0xE5484D

EVENT_LOOK = {
    "raid": ("⚔️", RED),
    "defense": ("🛡️", PLASMA),
    "scrim": ("🎯", AMBER),
    "training": ("📘", GREEN),
    "gamenight": ("🎲", PURPLE),
    "recruitment": ("📣", PURPLE),
    "other": ("📌", PURPLE),
}
MAX_NAMES = 60
MAX_MEDALS = 15

esc = discord.utils.escape_markdown


def card(
    title: str,
    *blocks: str | None,
    colour: int = PURPLE,
    thumb: str | None = None,
    footer: str | None = None,
    buttons: Sequence[ui.Item] = (),
) -> ui.LayoutView:
    """A titled card. Each block is separated by a line; empty blocks are dropped."""
    body = [b for b in blocks if b]
    container = ui.Container(accent_colour=colour)
    if thumb:
        head = [f"## {title}", *body[:1]]
        container.add_item(ui.Section(*head, accessory=ui.Thumbnail(thumb)))
        body = body[1:]
    else:
        container.add_item(ui.TextDisplay(f"## {title}"))
        if body:
            container.add_item(ui.TextDisplay(body.pop(0)))
    for block in body:
        container.add_item(ui.Separator())
        container.add_item(ui.TextDisplay(block))
    if buttons:
        container.add_item(ui.ActionRow(*buttons))
    if footer:
        container.add_item(ui.TextDisplay(f"-# {footer}"))
    view = ui.LayoutView(timeout=None)
    view.add_item(container)
    return view


def ok(title: str, text: str = "") -> ui.LayoutView:
    return card(title, text, colour=GREEN)


def error(text: str) -> ui.LayoutView:
    return card("That didn't work", text, colour=RED)


def bullets(lines: Iterable[str]) -> str:
    return "\n".join(f"- {line}" for line in lines)


def when(moment, style: str = "R") -> str:
    return discord.utils.format_dt(moment, style)


# --- verification -------------------------------------------------------------------------------------


def verify_panel(button: ui.Item) -> ui.LayoutView:
    return card(
        "Covenant Verification",
        "Link your Roblox account to get your rank, division roles and nickname.",
        "**1.** Press **Verify** to get your private code\n"
        "**2.** Join the verification game\n"
        "**3.** Enter the code, and you're done",
        footer="The game never asks for your password, and neither will we.",
        buttons=[button],
    )


def verify_code(code: str, expires: str, game_url: str) -> ui.LayoutView:
    buttons = [ui.Button(label="Open verification game", url=game_url)] if game_url else []
    return card(
        "Your verification code",
        f"# `{code[:3]} {code[3:]}`",
        "Join the verification game and enter this code. Your roles will appear here by themselves."
        if game_url
        else "The verification game's link hasn't been set up yet. Ask a member of High Command.",
        colour=PLASMA,
        footer=f"Expires {expires}. Don't share it: whoever enters it gets linked to your Discord.",
        buttons=buttons,
    )


def synced(title: str, report) -> ui.LayoutView:
    return card(
        title,
        f"**{esc(report.username)}**\n{rank_name(report.rank)}",
        "**Divisions**\n" + bullets(report.divisions) if report.divisions else None,
        "**Changes**\n" + bullets(report.changes) if report.changes else "Everything was already up to date.",
        "**Needs attention**\n" + bullets(report.warnings) if report.warnings else None,
        colour=AMBER if report.warnings else GREEN,
    )


def whois(row, thumb: str | None) -> ui.LayoutView:
    discord_line = f"<@{row['discord_id']}>" if row["discord_id"] else "Not linked"
    linked = f"\n**Linked** {when(row['linked_at'])} by {row['link_method']}" if row["linked_at"] else ""
    return card(
        esc(row["username"]),
        f"**Rank** {rank_name(row['rank'])}\n**Discord** {discord_line}{linked}",
        f"[Roblox profile](https://www.roblox.com/users/{row['roblox_id']}/profile)",
        thumb=thumb,
        footer=f"Roblox ID {row['roblox_id']}",
    )


def import_preview(plan, buttons: Sequence[ui.Item] = ()) -> ui.LayoutView:
    return card(
        "Import preview",
        f"**{len(plan.matches)}** can be linked\n**{len(plan.doubtful)}** look doubtful and will be left alone\n"
        f"**{len(plan.unmatched)}** have no matching name in the group",
        "Nothing has changed yet. Read through the attached list before you approve it.\n"
        "Anyone linked to the wrong account can fix it with `/verify`.",
        colour=PLASMA,
        footer="The button stops working after 10 minutes. Run the command again if you need longer.",
        buttons=buttons,
    )


# --- records ------------------------------------------------------------------------------------------


def bar(have: int, need: int, width: int = 12) -> str:
    filled = width if need <= 0 else min(width, have * width // need)
    return "▰" * filled + "▱" * (width - filled)


def profile(row, stats: Stats, hosted: int, medals, thumb: str | None) -> ui.LayoutView:
    return card(
        esc(row["username"]),
        f"**{rank_name(row['rank'])}**\nIn rank since {when(row['rank_since'], 'D')}",
        f"**Service record**\n`{stats.events:>4}` events attended\n`{stats.warfare:>4}` warfare\n"
        f"`{stats.trainings:>4}` trainings\n`{hosted:>4}` hosted",
        "**Medals**\n" + "\n".join(f"{m['emoji']} **{esc(m['name'])}**" for m in medals[:20])
        if medals
        else "**Medals**\nNone yet",
        thumb=thumb,
    )


def progress(row, stats: Stats, need: Requirement | None, thumb: str | None) -> ui.LayoutView:
    target = next_rank(row["rank"])
    if target is None or need is None:
        return card(
            esc(row["username"]),
            f"**{rank_name(row['rank'])}**",
            "Promotion from here is decided by command, not by requirements.",
            thumb=thumb,
        )
    lines = (
        ("Events", stats.events, need.events),
        ("Warfare", stats.warfare, need.warfare),
        ("Trainings", stats.trainings, need.trainings),
        ("Days in rank", stats.days, need.days),
    )
    return card(
        esc(row["username"]),
        f"{rank_name(row['rank'])} → **{rank_name(target)}**",
        "\n".join(
            f"{'✅' if have >= want else '▫️'} **{label}** {have}/{want}\n{bar(have, want)}"
            for label, have, want in lines
        ),
        thumb=thumb,
        colour=PLASMA,
        footer=None if ACTIVE else "These requirements are placeholders. The real ones are still being decided.",
    )


def leaderboard(rows, period: str) -> ui.LayoutView:
    medals = ("🥇", "🥈", "🥉")
    return card(
        "Leaderboard",
        f"Most events attended, {period}",
        "\n".join(
            f"{medals[i] if i < 3 else f'`{i + 1:>2}`'} **{esc(r['username'])}** · {r['events']}"
            for i, r in enumerate(rows)
        )
        or "No events logged yet.",
    )


# --- events -------------------------------------------------------------------------------------------


def event(row, people) -> ui.LayoutView:
    emoji, colour = EVENT_LOOK.get(row["type"], EVENT_LOOK["other"])
    facts = [f"**Host** {esc(row['host_name'])}"]
    if row["cohost_name"]:
        facts.append(f"**Co-host** {esc(row['cohost_name'])}")
    if row["result"]:
        facts.append(f"**Result** {RESULTS.get(row['result'], row['result'])}")
    facts.append(f"**When** {when(row['created_at'], 'f')}")
    names = [esc(p["username"]) for p in people[:MAX_NAMES]]
    if len(people) > MAX_NAMES:
        names.append(f"and {len(people) - MAX_NAMES} more")
    voided = row["voided_at"] is not None
    return card(
        f"{emoji} {EVENT_TYPES.get(row['type'], row['type'])}" + (" (voided)" if voided else ""),
        "\n".join(facts),
        f"**Attendance ({len(people)})**\n" + ", ".join(names),
        f"**Notes**\n{esc(row['notes'])}" if row["notes"] else None,
        colour=RED if voided else colour,
        footer=f"Event #{row['id']} · logged from {'the Rally Bay' if row['source'] == 'game' else 'Discord'}",
    )


def recent_events(rows) -> ui.LayoutView:
    return card(
        "Recent events",
        "\n".join(
            f"`#{r['id']}` {EVENT_LOOK.get(r['type'], EVENT_LOOK['other'])[0]} "
            f"**{EVENT_TYPES.get(r['type'], r['type'])}** · {esc(r['host_name'])} · "
            f"{r['attendance']} attended · {when(r['created_at'])}" + (" · *voided*" if r["voided_at"] else "")
            for r in rows
        )
        or "No events logged yet.",
    )


# --- promotions ---------------------------------------------------------------------------------------


def promotion(row, stats: Stats, need: Requirement, outcome: str | None = None) -> ui.LayoutView:
    from .buttons import PromotionButton  # the buttons need this module too

    return card(
        "Ready for promotion" if outcome is None else "Promotion reviewed",
        f"**{esc(row['username'])}**\n{rank_name(row['from_rank'])} → **{rank_name(row['to_rank'])}**",
        f"**Events** {stats.events}/{need.events}  ·  **Warfare** {stats.warfare}/{need.warfare}\n"
        f"**Trainings** {stats.trainings}/{need.trainings}  ·  **Days in rank** {stats.days}/{need.days}",
        outcome,
        colour=AMBER if outcome is None else (GREEN if row["status"] == "approved" else RED),
        buttons=[]
        if outcome
        else [PromotionButton("approve", row["id"]), PromotionButton("deny", row["id"])],
        footer=f"Promotion #{row['id']}",
    )


# --- medals and staff ---------------------------------------------------------------------------------


def medal_list(rows) -> ui.LayoutView:
    more = len(rows) - MAX_MEDALS
    return card(
        "Medals",
        "\n\n".join(
            f"{m['emoji']} **{esc(m['name'])}** · {m['holders']} awarded\n{esc(m['description'])}"
            for m in rows[:MAX_MEDALS]
        )
        or "No medals have been created yet.",
        footer=f"and {more} more" if more > 0 else None,
    )


def audit(actor: int | None, action: str, detail: str) -> ui.LayoutView:
    return card(action, detail, footer=f"By <@{actor}>" if actor else "Automatic")
