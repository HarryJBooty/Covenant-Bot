"""Tests against a real, throwaway Postgres. Roblox and Discord are faked."""

import asyncio
import json
from types import SimpleNamespace

import asyncpg
import discord
import pixeltable_pgserver as pgserver
import pytest

from covenant import requirements, ui
from covenant.app import EXTENSIONS, CovenantBot
from covenant.buttons import VerifyButton
from covenant.config import Config
from covenant.db import Database
from covenant.ranks import DIVISIONS, RANKS, highest_rank, next_rank, nickname, normalise, tier_for
from covenant.ranks import GROUP_ROLES, Tier, guess_group_roles
from covenant.importer import Candidate, plan_import, report
from covenant.roblox import GroupMember, RobloxClient
from covenant.requirements import Requirement, Stats
from covenant.roblox import Membership, RobloxError, RobloxUser
from covenant.service import Service, ServiceError, plan_roles
from covenant.web import KEY_HEADER, create_app

KEY = "test-key"
HEADERS = {KEY_HEADER: KEY}
OFFICER, RECRUIT, OTHER = 100, 200, 300


class FakeRoblox:
    def __init__(self):
        self.names = {OFFICER: "Boss", RECRUIT: "Recruit", OTHER: "Other"}
        self.memberships = {
            OFFICER: Membership(17, frozenset({16389801})),
            RECRUIT: Membership(1, frozenset({16389801, 32448744})),
            OTHER: Membership(0, frozenset()),
        }
        self.down = False

    async def membership(self, user_id):
        if self.down:
            raise RobloxError("down")
        return self.memberships[user_id]

    async def account_facts(self, user_id):
        return {"created": discord.utils.utcnow(), "old_names": ["Old_Name"], "friends": 3, "groups": 2}

    async def users_by_id(self, ids):
        if self.down:
            raise RobloxError("down")
        return {i: RobloxUser(i, self.names[i]) for i in ids if i in self.names}


@pytest.fixture(scope="session")
def postgres(tmp_path_factory):
    server = pgserver.get_server(tmp_path_factory.mktemp("pg"))
    yield server.get_uri()
    server.cleanup()


@pytest.fixture
async def service(postgres):
    conn = await asyncpg.connect(postgres)
    await conn.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public")
    # What the old bot left behind.
    await conn.execute("CREATE TABLE users (id INT); CREATE TABLE events (id INT PRIMARY KEY)")
    await conn.execute("CREATE TABLE event_attendance (event_id INT REFERENCES events(id))")
    await conn.close()
    db = await Database.connect(postgres)
    made = Service(db, FakeRoblox(), SimpleNamespace(enabled=False), lambda: None)
    yield made
    if made._tasks:
        await asyncio.gather(*made._tasks)
    await db.close()


@pytest.fixture
async def api(service, aiohttp_client):
    return await aiohttp_client(create_app(service, KEY), headers=HEADERS)


# --- ranks --------------------------------------------------------------------------------------------


def test_nicknames():
    assert nickname(9, "HB_lnsurgent") == nickname(11, "HB_lnsurgent") == "Major HB_lnsurgent"
    assert nickname(18, "Someone") == "Commander Someone"
    assert nickname(0, "Visitor") == "Visitor"
    assert all(len(nickname(n, "x" * 20)) <= 32 and nickname(n, "x" * 20).endswith("x" * 20) for n in RANKS)
    assert nickname(22, "x" * 20) == "Supreme " + "x" * 20


def test_rank_rules():
    assert highest_rank([18, 25, 1]) == 25
    assert highest_rank([16, 3]) == 3  # dividers never win
    assert highest_rank([]) == 0
    assert next_rank(3) == 5 and next_rank(15) is None and next_rank(18) is None and next_rank(None) is None
    assert [tier_for(n) for n in (None, 15, 17, 18, 19, 20, 22, 255)] == [
        Tier.MEMBER, Tier.MEMBER, Tier.OFFICER, Tier.OFFICER,
        Tier.HIGH_COMMAND, Tier.HIGH_COMMAND, Tier.LEAD_COMMAND, Tier.LEAD_COMMAND,
    ]  # fmt: skip
    assert normalise("[ SPECIES MAJOR III ]") == normalise(RANKS[9].name)
    keys = [normalise(n) for d in DIVISIONS.values() for n in (d.name, *d.aliases)]
    assert len(keys) == len(set(keys))


def test_plan_roles():
    ranks, divisions = {1: 11, 9: 19}, {7: 77, 8: 88}
    member = Membership(9, frozenset({7}))
    assert plan_roles({11, 88, 500}, member, ranks, divisions) == ({19, 77}, {11, 88})
    assert plan_roles({19, 77, 500}, member, ranks, divisions) == (set(), set())
    # Left the group: rank roles go, unrelated roles stay.
    assert plan_roles({19, 500}, Membership(0, frozenset()), ranks, divisions) == (set(), {19})
    # Their rank has no role set up yet: leave what they have alone.
    assert plan_roles({19}, Membership(10, frozenset()), ranks, divisions) == (set(), set())


def test_shared_roles_are_cumulative():
    shared = {1: 101, 9: 109, 17: 117, 19: 119, 22: 122}
    main = frozenset({16389801})
    got = {n: plan_roles((), Membership(n, main), {}, {}, shared)[0] for n in (0, 1, 7, 9, 15, 17, 19, 20, 22, 255)}
    assert got[0] == set() and got[1] == got[7] == {101}
    assert got[9] == got[15] == {101, 109} and got[17] == {101, 109, 117}
    assert got[19] == got[20] == {101, 109, 117, 119}
    assert got[22] == got[255] == set(shared.values())
    # Demoted from General to Major: the higher ones go, unrelated roles stay.
    assert plan_roles({101, 109, 117, 119, 5}, Membership(9, main), {}, {}, shared) == (set(), {117, 119})


def test_guessing_shared_roles():
    def guess(*names):
        return {GROUP_ROLES[n].name: names[i] for n, i in guess_group_roles(dict(enumerate(names))).items()}

    assert guess("[ COVENANT ]", "[ NCO ]", "[ OFFICER CORPS ]", "[ COMMAND ]", "[ HIGH COMMAND ]", "Announcements") == {
        "Covenant": "[ COVENANT ]", "NCO": "[ NCO ]", "Officer Corps": "[ OFFICER CORPS ]",
        "Command": "[ COMMAND ]", "High Command": "[ HIGH COMMAND ]",
    }  # fmt: skip
    assert guess("The Covenant", "Non-Commissioned Officers", "The Officer Corps", "Covenant Command", "𝐇𝐈𝐆𝐇 𝐂𝐎𝐌𝐌𝐀𝐍𝐃") == {
        "Covenant": "The Covenant", "NCO": "Non-Commissioned Officers", "Officer Corps": "The Officer Corps",
        "Command": "Covenant Command", "High Command": "𝐇𝐈𝐆𝐇 𝐂𝐎𝐌𝐌𝐀𝐍𝐃",
    }  # fmt: skip
    assert guess("High Command A", "High Command B", "Uncommon", "Commander Ping") == {}  # unclear: ask


async def test_shared_roles_screen_saves_only_safe_choices(service):
    from covenant.cogs.setup import GroupRolesView

    def role(id, name, position):
        made = FakeRole(id, name, position)
        made.mention, made.permissions = f"<@&{id}>", discord.Permissions.none()
        return made

    covenant, nco, major = role(1, "COVENANT", 1), role(2, "NCO", 2), role(3, "Species Major I", 3)
    roles = [covenant, nco, major]
    guild = SimpleNamespace(
        roles=roles, owner_id=9, me=SimpleNamespace(top_role=role(99, "Bot", 99)),
        get_role=lambda i: discord.utils.get(roles, id=i),
    )  # fmt: skip
    replies = []

    async def reply(*, view, ephemeral=False):
        replies.append(json.dumps(view.to_components()))

    interaction = SimpleNamespace(
        client=SimpleNamespace(service=service), guild=guild,
        user=SimpleNamespace(id=9, guild_permissions=discord.Permissions(administrator=True)),
        response=SimpleNamespace(send_message=reply, edit_message=reply),
    )  # fmt: skip
    view = GroupRolesView({})
    for number, select in view.selects.items():
        select.chosen = {1: covenant, 9: major}.get(number)
    assert len(view.to_components()[0]["components"]) == 13
    await view.save(interaction)
    assert "already a rank" in replies[-1] and "group_roles" not in service.settings
    view.selects[9].chosen = nco
    await view.save(interaction)
    assert "Shared roles saved" in replies[-1]
    assert service.role_map(guild).groups == {1: covenant, 9: nco}


# --- database -----------------------------------------------------------------------------------------


async def test_migration_clears_old_tables_and_reruns_safely(service):
    await service.db.migrate()
    names = {r[0] for r in await service.db.pool.fetch(
        "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'")}  # fmt: skip
    assert not names & {"users", "events", "event_attendance", "duels"}
    assert {"members", "event_logs", "medals"} <= names


async def test_linking_moves_between_accounts(service):
    db = service.db
    assert await db.link(1, RECRUIT, "Recruit", "game") is None
    assert await db.link(2, RECRUIT, "Recruit", "game") == 1  # same Roblox, new Discord
    assert await db.member_by_discord(1) is None
    await db.link(2, OTHER, "Other", "game")  # same Discord, new Roblox
    assert (await db.member_by_discord(2))["roblox_id"] == OTHER
    assert (await db.member(RECRUIT))["discord_id"] is None


async def test_rank_time_restarts_only_on_change(service):
    db = service.db
    await db.upsert_members({RECRUIT: "Recruit"})
    await db.pool.execute("UPDATE members SET rank_since = now() - interval '9 days'")
    await db.set_rank(RECRUIT, 1)  # first time we learn it
    assert (await db.stats(RECRUIT, since_rank=True)).days == 9
    await db.set_rank(RECRUIT, 1)
    assert (await db.stats(RECRUIT, since_rank=True)).days == 9
    await db.set_rank(RECRUIT, 2)
    assert (await db.stats(RECRUIT, since_rank=True)).days == 0


async def test_sync_changes_nothing_when_roblox_is_down(service):
    await service.db.link(1, RECRUIT, "Recruit", "game")
    await service.sync(1)
    service.roblox.down = True
    with pytest.raises(RobloxError):
        await service.sync(1)
    assert (await service.db.member(RECRUIT))["rank"] == 1


# --- game API -----------------------------------------------------------------------------------------


async def test_key_is_required(service, aiohttp_client):
    client = await aiohttp_client(create_app(service, KEY))
    assert (await client.get("/health")).status == 200
    assert (await client.get(f"/v1/host/{OFFICER}")).status == 401
    assert (await client.get(f"/v1/host/{OFFICER}", headers={KEY_HEADER: "nope"})).status == 401
    unset = await aiohttp_client(create_app(service, ""))
    assert (await unset.get(f"/v1/host/{OFFICER}", headers={KEY_HEADER: ""})).status == 503


async def test_verify_flow(service, api):
    code = await service.db.create_code(1, "harry")
    data = {"robloxId": RECRUIT, "code": code}
    response = await api.post("/v1/verify/lookup", json=data)
    assert (await response.json())["discordName"] == "harry"
    result = await (await api.post("/v1/verify/confirm", json=data)).json()
    assert result["ok"] and result["nickname"] == "Minor Recruit"
    assert (await service.db.member_by_discord(1))["roblox_id"] == RECRUIT
    assert (await api.post("/v1/verify/confirm", json=data)).status == 422  # codes work once


async def test_new_code_replaces_old_and_expired_fails(service, api):
    old = await service.db.create_code(1, "harry")
    new = await service.db.create_code(1, "harry")
    assert old == new or await service.db.find_code(old) is None
    await service.db.pool.execute("UPDATE verify_codes SET expires_at = now() - interval '1 second'")
    assert (await api.post("/v1/verify/confirm", json={"robloxId": RECRUIT, "code": new})).status == 422


async def test_code_is_kept_when_roblox_is_down(service, api):
    code = await service.db.create_code(1, "harry")
    service.roblox.down = True
    data = {"robloxId": RECRUIT, "code": code}
    assert (await api.post("/v1/verify/confirm", json=data)).status == 503
    service.roblox.down = False
    assert (await api.post("/v1/verify/confirm", json=data)).status == 200


async def test_guessing_codes_is_blocked(service, api):
    code = await service.db.create_code(1, "harry")
    wrong = "000000" if code != "000000" else "111111"
    for _ in range(8):
        await api.post("/v1/verify/lookup", json={"robloxId": OTHER, "code": wrong})
    response = await api.post("/v1/verify/lookup", json={"robloxId": OTHER, "code": code})
    assert "Too many" in (await response.json())["error"]
    assert (await api.post("/v1/verify/lookup", json={"robloxId": RECRUIT, "code": code})).status == 200


async def test_events_are_logged_once_by_officers(service, api):
    data = {"requestId": "abcdefgh", "type": "raid", "hostId": OFFICER, "attendees": [RECRUIT], "result": "win"}
    first = await (await api.post("/v1/events", json=data)).json()
    again = await (await api.post("/v1/events", json=data)).json()
    assert first["attendance"] == 2 and not first["duplicate"]  # the host counts
    assert again["duplicate"] and again["eventId"] == first["eventId"]
    assert await service.db.stats(RECRUIT, since_rank=True) == Stats(events=1, warfare=1)
    assert await service.db.hosted(OFFICER) == 1
    assert (await service.db.leaderboard(30))[0]["events"] == 1

    denied = {**data, "requestId": "ijklmnop", "hostId": RECRUIT}
    assert (await api.post("/v1/events", json=denied)).status == 403

    await service.void_event(first["eventId"], 1)
    assert (await service.db.stats(RECRUIT, since_rank=True)).events == 0
    with pytest.raises(ServiceError):
        await service.void_event(first["eventId"], 1)


@pytest.mark.parametrize(
    "change",
    [{"type": "party"}, {"attendees": []}, {"attendees": ["x"]}, {"attendees": [True]}, {"hostId": -1},
     {"requestId": "short"}, {"result": "maybe"}, {"attendees": list(range(1, 202))}],
)  # fmt: skip
async def test_bad_events_are_refused(api, change):
    data = {"requestId": "abcdefgh", "type": "raid", "hostId": OFFICER, "attendees": [RECRUIT], **change}
    assert (await api.post("/v1/events", json=data)).status == 400


async def test_host_check(api):
    assert (await (await api.get(f"/v1/host/{OFFICER}")).json())["canLog"] is True
    assert (await (await api.get(f"/v1/host/{RECRUIT}")).json())["canLog"] is False


# --- promotions and medals ----------------------------------------------------------------------------


async def test_promotions(service, monkeypatch):
    db = service.db
    await db.link(1, RECRUIT, "Recruit", "game")
    await db.set_rank(RECRUIT, 1)
    monkeypatch.setitem(requirements.REQUIREMENTS, 1, Requirement(0, 0, 0, 0))
    await service.check_promotion(RECRUIT)
    assert await db.pending_promotions() == []  # switched off while requirements are placeholders

    monkeypatch.setattr(requirements, "ACTIVE", True)
    await service.check_promotion(RECRUIT)
    await service.check_promotion(RECRUIT)
    (pending,) = await db.pending_promotions()
    assert (pending["from_rank"], pending["to_rank"]) == (1, 2)
    assert "Species Minor II " in await service.review_promotion(pending["id"], True, 9)
    with pytest.raises(ServiceError):
        await service.review_promotion(pending["id"], False, 9)
    await db.set_rank(RECRUIT, 2)  # ranked up by hand
    assert (await db.promotion(pending["id"]))["status"] == "closed"


async def test_medals(service):
    db = service.db
    await db.upsert_members({RECRUIT: "Recruit"})
    assert await db.create_medal("Valor", "🎖️", "Bravery")
    assert not await db.create_medal("valor", "🎖️", "Again")
    medal = await db.medal("VALOR")
    assert await db.award_medal(medal["id"], RECRUIT, None, 1)
    assert not await db.award_medal(medal["id"], RECRUIT, None, 1)
    assert [m["name"] for m in await db.member_medals(RECRUIT)] == ["Valor"]
    assert await db.revoke_medal(medal["id"], RECRUIT)


# --- Discord ------------------------------------------------------------------------------------------


async def test_every_card_is_within_discords_limits(service):
    db = service.db
    crowd = {i: f"Long_Username_{i:06d}" for i in range(1000, 1150)}
    event_id, _ = await db.log_event(
        type="raid", users=crowd, host_id=1000, cohost_id=1001, attendees=set(crowd),
        result="win", notes="n" * 500, source="game",
    )  # fmt: skip
    row, need = await db.member(1000), Requirement()
    await db.set_rank(1000, 1)
    promotion_id = await db.open_promotion(1000, 1, 2)
    row = await db.member(1000)
    for n in range(25):
        await db.create_medal(f"Medal {n} " + "m" * 40, "🎖️", "d" * 150)
        await db.award_medal((await db.medals())[n]["id"], 1000, None, 1)
    cards = [
        ui.event(await db.event(event_id), await db.event_attendees(event_id)),
        ui.recent_events(await db.recent_events()),
        ui.promotion(await db.promotion(promotion_id), Stats(), need),
        ui.profile(row, Stats(), 1, await db.member_medals(1000), "https://example.com/a.png"),
        ui.progress(row, Stats(3, 1, 0, 2), need, "https://example.com/a.png"),
        ui.progress(row, Stats(), None, None),
        ui.leaderboard(await db.leaderboard(None), "all time"),
        ui.medal_list(await db.medals()),
        ui.whois(row, None),
        ui.verify_panel(VerifyButton()),
        ui.verify_code("123456", "soon", "https://www.roblox.com/games/1"),
        ui.verify_code("123456", "soon", ""),
        ui.error("No"),
        ui.ok("Done"),
        ui.audit(None, "A", "B"),
    ]
    for view in cards:
        assert view.to_components()
        assert view.content_length() <= 4000


async def test_commands_load():
    bot = CovenantBot(Config("t", "d"))
    for name in EXTENSIONS:
        await bot.load_extension(f"covenant.cogs.{name}")
    commands = bot.tree.get_commands()
    assert {c.name for c in commands} == {
        "verify", "update", "whois", "forcelink", "unlink", "event", "profile", "progress",
        "leaderboard", "promotions", "medal", "setup",
    }  # fmt: skip
    for command in commands:
        assert command.to_dict(bot.tree)
    assert bot.intents.members and not bot.intents.message_content
    from covenant.cogs.events import LogEventModal

    assert len(LogEventModal("raid", None, None).to_components()) == 3


class FakeRole:
    def __init__(self, id, name, position):
        self.id, self.name, self.position, self.managed = id, name, position, False

    def is_default(self):
        return False

    def __lt__(self, other):
        return self.position < other.position

    def __ge__(self, other):
        return self.position >= other.position


async def test_sync_applies_roles_and_nickname(service):
    """The whole path, using role names written the way the server writes them."""
    roles = [FakeRole(i, f"[ {r.name.upper()} ]", i) for i, r in enumerate(RANKS.values(), start=1)]
    minor, warrior = roles[0], roles[3]
    rangers, spare = FakeRole(50, "Navy Rangers", 50), FakeRole(51, "Event Ping", 51)
    everyone = [*roles, rangers, spare]
    me = SimpleNamespace(top_role=FakeRole(99, "Bot", 99))
    calls = {}

    class Member:
        id, display_name, roles = 1, "harry", [warrior, spare]

        async def add_roles(self, *r, reason):
            calls["add"] = set(r)

        async def remove_roles(self, *r, reason):
            calls["remove"] = set(r)

        async def edit(self, *, nick, reason):
            calls["nick"] = nick

    member = Member()
    guild = SimpleNamespace(
        roles=everyone, me=me, owner_id=2, get_member=lambda i: member,
        get_role=lambda i: discord.utils.get(everyone, id=i), get_channel=lambda i: None,
    )  # fmt: skip
    member.guild = guild
    service.get_guild = lambda: guild
    await service.db.link(1, RECRUIT, "Recruit", "game")
    report = await service.sync(1)
    assert calls == {"add": {minor, rangers}, "remove": {warrior}, "nick": "Minor Recruit"}
    assert report.warnings == [] and report.divisions == ["Navy Rangers"]
    assert ui.synced("Updated", report).to_components()


# --- importing existing members -----------------------------------------------------------------------


def person(id, *names, ranks=(1,)):
    return Candidate(id, f"user{id}", names, frozenset(ranks))


def test_import_only_takes_safe_matches():
    group = [
        GroupMember(10, "Alpha_One", 1), GroupMember(11, "Bravo", 9), GroupMember(12, "Chief", 17),
        GroupMember(13, "Delta", 1), GroupMember(14, "Echo", 1), GroupMember(15, "Major", 1),
        GroupMember(16, "Foxtrot", 1),
    ]  # fmt: skip
    plan = plan_import(
        [
            person(1, "Minor alpha_one", "whatever"),
            person(2, "[Elite] Major Bravo", ranks=(9,)),
            person(3, "Officer Chief", ranks=(17,)),  # has permissions: must verify
            person(4, "Chief", ranks=(1,)),  # somebody posing as them
            person(5, "Delta"), person(6, "xX Delta Xx"),  # two claims on one account
            person(7, "Echo"),  # already linked
            person(8, "Major Nobody"),  # "Major" is a rank word, not the user called Major
            person(9, "Foxtrot", ranks=(9,)),  # roles disagree
            person(10, "Foxtrot or Bravo"),  # ambiguous
            person(11, "Foxtrot", ranks=()),
        ],
        group, linked={14},
    )  # fmt: skip
    assert {(m.candidate.discord_id, m.account.id) for m in plan.matches} == {(1, 10), (2, 11)}
    assert {c.discord_id for c, _ in plan.doubtful} == {3, 4, 5, 6, 7, 9, 10, 11}
    assert [c.discord_id for c in plan.unmatched] == [8]
    assert "user1 -> Alpha_One" in report(plan)
    assert ui.import_preview(plan).to_components()


async def test_import_never_replaces_links(service):
    db = service.db
    await db.link(1, RECRUIT, "Recruit", "game")
    assert not await db.link_if_free(2, RECRUIT, "Recruit", "import")  # Roblox account taken
    assert not await db.link_if_free(1, OTHER, "Other", "import")  # Discord account taken
    assert (await db.member_by_discord(1))["roblox_id"] == RECRUIT
    assert await db.link_if_free(2, OTHER, "Other", "import")


async def test_run_import(service):
    good = plan_import([person(1, "Recruit")], [GroupMember(RECRUIT, "Recruit", 1)], ()).matches
    # Promoted to officer between the preview and the click.
    stale = plan_import([person(2, "Boss")], [GroupMember(OFFICER, "Boss", 1)], ()).matches
    assert await service.run_import(good + stale, 9) == (1, 1, 0)
    assert (await service.db.member_by_discord(1))["link_method"] == "import"
    assert await service.db.member_by_discord(2) is None
    assert await service.run_import(good, 9) == (0, 1, 0)
    # Verifying properly afterwards wins.
    await service.link(3, RECRUIT, "Recruit", "game")
    assert await service.db.member_by_discord(1) is None


# --- members waiting for a background check -----------------------------------------------------------


async def test_basic_members_get_nothing():
    basic = {"id": 12884901889, "name": "Member", "rank": 1}
    minor = {"id": 91681350, "name": "Species Minor III", "rank": 1}
    main, rangers = {"id": 16389801}, {"id": 32448744}
    client = RobloxClient(None)

    async def membership(*entries):
        async def fake(*args, **kwargs):
            return {"data": [{"group": g, "role": r} for g, r in entries]}

        client._json = fake
        return await client.membership(1)

    waiting = await membership((main, basic), (rangers, {"id": 5, "name": "Ranger", "rank": 2}))
    assert waiting.pending and waiting.rank == 0
    assert plan_roles({11, 77, 500}, waiting, {1: 11}, {32448744: 77}) == (set(), {11, 77})

    for roles in ([minor], [basic, minor]):
        cleared = await membership(*((main, r) for r in roles))
        assert not cleared.pending and cleared.rank == 1
    outsider = await membership((rangers, {"id": 5, "name": "Ranger", "rank": 2}))
    assert not outsider.pending and outsider.rank == 0

    plan = plan_import([person(1, "Newbie", ranks=())], [GroupMember(10, "Newbie", 0)], ())
    assert not plan.matches and len(plan.doubtful) == 1


# --- background checks --------------------------------------------------------------------------------

WAITING = Membership(0, frozenset({16389801, 32448744}))


class FakeChannel:
    def __init__(self, id=1):
        self.id, self.mention, self.sent, self.edits = id, "#c", [], []

    async def send(self, *, view, allowed_mentions=None):
        assert view.to_components() and view.content_length() <= 4000
        self.sent.append((json.dumps(view.to_components()), allowed_mentions))
        return SimpleNamespace(id=900 + len(self.sent))

    def get_partial_message(self, id):
        async def edit(*, view):
            self.edits.append(json.dumps(view.to_components()))

        return SimpleNamespace(edit=edit)


@pytest.fixture
async def checks(service, monkeypatch):
    """The service with a fake Inquisition channel and an inquisitor."""
    channel, inquisitors = FakeChannel(), FakeRole(70, "Covenant Inquisition", 5)
    guild = SimpleNamespace(
        roles=[inquisitors],
        get_channel=lambda i: channel,
        get_channel_or_thread=lambda i: channel,
        get_role=lambda i: None,
    )
    service.get_guild = lambda: guild
    monkeypatch.setattr(service, "channel", lambda kind: channel if kind == "inquisition" else None)

    async def nobody(discord_id):
        return None

    monkeypatch.setattr(service, "_find_member", nobody)
    service.roblox.memberships[RECRUIT] = WAITING

    def member(id, *roles):
        return SimpleNamespace(
            id=id, roles=list(roles), guild_permissions=SimpleNamespace(administrator=False)
        )

    async def settle():
        while service._tasks:
            await asyncio.gather(*service._tasks)

    return SimpleNamespace(
        service=service, channel=channel, settle=settle, inquisitor=member(8, inquisitors), member=member
    )


async def test_check_is_posted_once_after_verifying(checks, aiohttp_client):
    service = checks.service
    api = await aiohttp_client(create_app(service, KEY), headers=HEADERS)
    code = await service.db.create_code(1, "harry", 55)
    result = await (await api.post("/v1/verify/confirm", json={"robloxId": RECRUIT, "code": code})).json()
    assert "background check" in result["message"]
    await checks.settle()
    await service.sync(1)
    await checks.settle()
    (done,) = [s for s in checks.channel.sent if "Verification complete" in s[0]]
    assert "You don't need to do anything else" in done[0]
    assert [u.id for u in done[1].users] == [1]
    (card,) = [s for s in checks.channel.sent if "Background check needed" in s[0]]
    assert "/background-check roblox-username: Recruit" in card[0] and "/xt robloxusername: Recruit" in card[0]
    assert "<@&70>" in card[0] and [r.id for r in card[1].roles] == [70]
    assert (await service.db.member(RECRUIT))["rank"] == 0


async def test_ranked_then_approved(checks):
    service = checks.service
    await service.link(1, RECRUIT, "Recruit", "game")
    await checks.settle()
    check = await service.db.open_check(RECRUIT)
    service.roblox.memberships[RECRUIT] = Membership(1, WAITING.groups)
    reply = await service.review_check(check["id"], True, checks.inquisitor)
    assert "aren't ranked" not in json.dumps(reply.to_components())
    await checks.settle()
    assert (await service.db.check(check["id"]))["outcome"] == "ranked"
    assert "Background check passed" in checks.channel.edits[-1]
    with pytest.raises(ServiceError):
        await service.review_check(check["id"], True, checks.inquisitor)


async def test_approved_without_ranking_gives_minor_until_ranked(checks):
    service = checks.service
    await service.link(1, RECRUIT, "Recruit", "game")
    await checks.settle()
    check = await service.db.open_check(RECRUIT)
    reply = json.dumps((await service.review_check(check["id"], True, checks.inquisitor)).to_components())
    assert "Remember to rank them" in reply and "Species Minor III" in reply
    report = await service.sync(1)
    assert (report.rank, report.nickname, report.divisions) == (1, "Minor Recruit", ["Navy Rangers"])
    assert "not ranked yet" in checks.channel.edits[-1]
    service.roblox.memberships[RECRUIT] = Membership(2, WAITING.groups)
    assert (await service.sync(1)).rank == 2
    await checks.settle()
    assert "Background check passed" in checks.channel.edits[-1]
    # Put back to the basic role later: that needs a fresh check, not the old approval.
    service.roblox.memberships[RECRUIT] = WAITING
    assert (await service.sync(1)).state == "pending"
    await checks.settle()


async def test_denied_stays_denied_until_approved(checks):
    service = checks.service
    await service.link(1, RECRUIT, "Recruit", "game")
    await checks.settle()
    check = await service.db.open_check(RECRUIT)
    await service.review_check(check["id"], False, checks.inquisitor, "Known exploiter")
    assert "Known exploiter" in checks.channel.edits[-1]
    report = await service.sync(1)
    assert (report.rank, report.state) == (0, "denied")
    await service.review_check(check["id"], True, checks.inquisitor)
    assert (await service.sync(1)).rank == 1


async def test_who_may_review(checks):
    service = checks.service
    await service.link(1, RECRUIT, "Recruit", "game")
    await service.db.link(20, OFFICER, "Boss", "game")
    await service.db.set_rank(OFFICER, 18)
    await checks.settle()
    check = await service.db.open_check(RECRUIT)
    for reviewer in (checks.member(9), checks.member(20), checks.member(1, *checks.inquisitor.roles)):
        with pytest.raises(ServiceError):  # nobody, a Commander, and the person being checked
            await service.review_check(check["id"], True, reviewer)
    await service.db.set_rank(OFFICER, 19)
    await service.review_check(check["id"], True, checks.member(20))


async def test_leaving_the_group_closes_the_check(checks):
    service = checks.service
    await service.link(1, RECRUIT, "Recruit", "game")
    await checks.settle()
    service.roblox.memberships[RECRUIT] = Membership(0, frozenset())
    assert (await service.sync(1)).state == "outside"
    await checks.settle()
    assert "left the Roblox group" in checks.channel.edits[-1]
    for state in ("ranked", "pending", "denied", "outside", "later"):
        assert ui.verified(1, "Recruit", state).to_components()
