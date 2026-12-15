"""Postgres access. All SQL lives here."""

import json
import secrets
from datetime import datetime, timedelta, timezone

import asyncpg

from .requirements import WARFARE_TYPES, Stats

CODE_LIFETIME = timedelta(minutes=10)

# Append only. Never edit an entry that has been deployed.
MIGRATIONS: list[str] = [
    """
    -- Tables from the first version of the bot. Its data is being scrapped on purpose.
    DROP TABLE IF EXISTS event_attendance, events, duels, users;

    CREATE TABLE settings (key TEXT PRIMARY KEY, value JSONB NOT NULL);

    -- One row per Roblox account seen, linked to Discord or not, so attendance counts before verifying.
    CREATE TABLE members (
        roblox_id BIGINT PRIMARY KEY,
        username TEXT NOT NULL,
        discord_id BIGINT UNIQUE,
        linked_at TIMESTAMPTZ,
        link_method TEXT,
        rank INTEGER,
        rank_since TIMESTAMPTZ NOT NULL DEFAULT now()
    );

    CREATE TABLE verify_codes (
        code TEXT PRIMARY KEY,
        discord_id BIGINT UNIQUE NOT NULL,
        discord_name TEXT NOT NULL,
        expires_at TIMESTAMPTZ NOT NULL
    );

    CREATE TABLE event_logs (
        id SERIAL PRIMARY KEY,
        request_id TEXT UNIQUE,
        type TEXT NOT NULL,
        host_id BIGINT NOT NULL REFERENCES members(roblox_id),
        cohost_id BIGINT REFERENCES members(roblox_id),
        result TEXT,
        notes TEXT,
        source TEXT NOT NULL,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        voided_at TIMESTAMPTZ,
        voided_by BIGINT
    );

    CREATE TABLE event_attendees (
        event_id INTEGER NOT NULL REFERENCES event_logs(id) ON DELETE CASCADE,
        roblox_id BIGINT NOT NULL REFERENCES members(roblox_id),
        PRIMARY KEY (event_id, roblox_id)
    );
    CREATE INDEX event_attendees_member ON event_attendees (roblox_id);

    CREATE TABLE promotions (
        id SERIAL PRIMARY KEY,
        roblox_id BIGINT NOT NULL REFERENCES members(roblox_id),
        from_rank INTEGER NOT NULL,
        to_rank INTEGER NOT NULL,
        status TEXT NOT NULL DEFAULT 'pending',
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        reviewed_by BIGINT,
        reviewed_at TIMESTAMPTZ
    );
    -- One decision per person per rank: a denial sticks until their rank changes.
    CREATE UNIQUE INDEX promotions_open ON promotions (roblox_id, from_rank) WHERE status <> 'closed';

    CREATE TABLE medals (
        id SERIAL PRIMARY KEY,
        name TEXT NOT NULL,
        emoji TEXT NOT NULL,
        description TEXT NOT NULL
    );
    CREATE UNIQUE INDEX medals_name ON medals (lower(name));

    CREATE TABLE medal_awards (
        medal_id INTEGER NOT NULL REFERENCES medals(id) ON DELETE CASCADE,
        roblox_id BIGINT NOT NULL REFERENCES members(roblox_id),
        reason TEXT,
        awarded_by BIGINT NOT NULL,
        awarded_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        PRIMARY KEY (medal_id, roblox_id)
    );

    CREATE TABLE audit_log (
        id SERIAL PRIMARY KEY,
        at TIMESTAMPTZ NOT NULL DEFAULT now(),
        actor_id BIGINT,
        action TEXT NOT NULL,
        detail TEXT NOT NULL
    );
    """,
    """
    -- Where /verify was used, so the result can be announced there.
    ALTER TABLE verify_codes ADD COLUMN channel_id BIGINT;

    -- status: pending, approved (not ranked on Roblox yet), denied, or closed (ranked, or left the group).
    CREATE TABLE background_checks (
        id SERIAL PRIMARY KEY,
        roblox_id BIGINT NOT NULL REFERENCES members(roblox_id),
        status TEXT NOT NULL DEFAULT 'pending',
        outcome TEXT,
        facts TEXT,
        reason TEXT,
        reviewed_by BIGINT,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        channel_id BIGINT,
        message_id BIGINT
    );
    CREATE UNIQUE INDEX background_checks_open ON background_checks (roblox_id) WHERE status <> 'closed';
    """,
]


class Database:
    def __init__(self, pool: asyncpg.Pool):
        self.pool = pool

    @classmethod
    async def connect(cls, url: str) -> "Database":
        db = cls(await asyncpg.create_pool(url, min_size=1, max_size=8))
        await db.migrate()
        return db

    async def close(self) -> None:
        await self.pool.close()

    async def migrate(self) -> None:
        async with self.pool.acquire() as conn, conn.transaction():
            await conn.execute("SELECT pg_advisory_xact_lock(16389801)")
            await conn.execute("CREATE TABLE IF NOT EXISTS schema_version (version INTEGER NOT NULL)")
            version = await conn.fetchval("SELECT COALESCE(MAX(version), 0) FROM schema_version")
            for number, sql in enumerate(MIGRATIONS[version:], start=version + 1):
                await conn.execute(sql)
                await conn.execute("INSERT INTO schema_version VALUES ($1)", number)

    # --- settings ---------------------------------------------------------------------------------

    async def settings(self) -> dict:
        rows = await self.pool.fetch("SELECT key, value FROM settings")
        return {r["key"]: json.loads(r["value"]) for r in rows}

    async def set_setting(self, key: str, value) -> None:
        await self.pool.execute(
            "INSERT INTO settings VALUES ($1, $2::jsonb) "
            "ON CONFLICT (key) DO UPDATE SET value = excluded.value",
            key,
            json.dumps(value),
        )

    # --- members ----------------------------------------------------------------------------------

    async def member(self, roblox_id: int) -> asyncpg.Record | None:
        return await self.pool.fetchrow("SELECT * FROM members WHERE roblox_id = $1", roblox_id)

    async def member_by_discord(self, discord_id: int) -> asyncpg.Record | None:
        return await self.pool.fetchrow("SELECT * FROM members WHERE discord_id = $1", discord_id)

    async def members_by_discord(self, discord_ids: list[int]) -> dict[int, asyncpg.Record]:
        rows = await self.pool.fetch(
            "SELECT * FROM members WHERE discord_id = ANY($1::bigint[])", discord_ids
        )
        return {r["discord_id"]: r for r in rows}

    async def linked_members(self) -> list[asyncpg.Record]:
        return await self.pool.fetch(
            "SELECT * FROM members WHERE discord_id IS NOT NULL ORDER BY roblox_id"
        )

    @staticmethod
    async def _upsert(conn, users: dict[int, str]) -> None:
        await conn.executemany(
            "INSERT INTO members (roblox_id, username) VALUES ($1, $2) "
            "ON CONFLICT (roblox_id) DO UPDATE SET username = excluded.username",
            sorted(users.items()),
        )

    async def upsert_members(self, users: dict[int, str]) -> None:
        async with self.pool.acquire() as conn, conn.transaction():
            await self._upsert(conn, users)

    async def set_rank(self, roblox_id: int, rank: int) -> None:
        """Record a rank. Time in rank restarts only when a known rank changes."""
        async with self.pool.acquire() as conn, conn.transaction():
            await conn.execute(
                "UPDATE members SET rank = $2, rank_since = CASE WHEN rank IS NOT NULL AND rank <> $2 "
                "THEN now() ELSE rank_since END WHERE roblox_id = $1",
                roblox_id,
                rank,
            )
            await conn.execute(
                "UPDATE promotions SET status = 'closed' "
                "WHERE roblox_id = $1 AND from_rank <> $2 AND status <> 'closed'",
                roblox_id,
                rank,
            )

    async def link(self, discord_id: int, roblox_id: int, username: str, method: str) -> int | None:
        """Link two accounts. Returns the other Discord ID this Roblox account was linked to, if any."""
        async with self.pool.acquire() as conn, conn.transaction():
            await self._upsert(conn, {roblox_id: username})
            previous = await conn.fetchval(
                "SELECT discord_id FROM members WHERE roblox_id = $1 FOR UPDATE", roblox_id
            )
            await conn.execute(
                "UPDATE members SET discord_id = NULL, linked_at = NULL, link_method = NULL "
                "WHERE discord_id = $1 AND roblox_id <> $2",
                discord_id,
                roblox_id,
            )
            await conn.execute(
                "UPDATE members SET discord_id = $1, linked_at = now(), link_method = $3 "
                "WHERE roblox_id = $2",
                discord_id,
                roblox_id,
                method,
            )
            await conn.execute("DELETE FROM verify_codes WHERE discord_id = $1", discord_id)
        return previous if previous != discord_id else None

    async def link_if_free(self, discord_id: int, roblox_id: int, username: str, method: str) -> bool:
        """Link two accounts only if neither is linked yet. Never replaces a link someone made."""
        async with self.pool.acquire() as conn:
            try:
                async with conn.transaction():
                    await self._upsert(conn, {roblox_id: username})
                    result = await conn.execute(
                        "UPDATE members SET discord_id = $1, linked_at = now(), link_method = $3 "
                        "WHERE roblox_id = $2 AND discord_id IS NULL",
                        discord_id,
                        roblox_id,
                        method,
                    )
            except asyncpg.UniqueViolationError:
                return False  # that Discord account is linked to a different Roblox account
        return result != "UPDATE 0"

    async def unlink(self, discord_id: int) -> bool:
        result = await self.pool.execute(
            "UPDATE members SET discord_id = NULL, linked_at = NULL, link_method = NULL "
            "WHERE discord_id = $1",
            discord_id,
        )
        return result != "UPDATE 0"

    # --- verification codes -----------------------------------------------------------------------

    async def create_code(
        self, discord_id: int, discord_name: str, channel_id: int | None = None
    ) -> str:
        await self.pool.execute("DELETE FROM verify_codes WHERE expires_at < now()")
        while True:
            code = f"{secrets.randbelow(1_000_000):06d}"
            try:
                await self.pool.execute(
                    "INSERT INTO verify_codes (code, discord_id, discord_name, expires_at, channel_id) "
                    "VALUES ($1, $2, $3, $4, $5) ON CONFLICT (discord_id) "
                    "DO UPDATE SET code = excluded.code, discord_name = excluded.discord_name, "
                    "expires_at = excluded.expires_at, channel_id = excluded.channel_id",
                    code,
                    discord_id,
                    discord_name,
                    datetime.now(timezone.utc) + CODE_LIFETIME,
                    channel_id,
                )
                return code
            except asyncpg.UniqueViolationError:
                continue  # someone else holds that code right now

    async def find_code(self, code: str) -> asyncpg.Record | None:
        return await self.pool.fetchrow(
            "SELECT * FROM verify_codes WHERE code = $1 AND expires_at > now()", code
        )

    async def take_code(self, code: str) -> asyncpg.Record | None:
        """Use a code up. Only one caller can ever get it."""
        return await self.pool.fetchrow(
            "DELETE FROM verify_codes WHERE code = $1 AND expires_at > now() RETURNING *", code
        )

    # --- events -----------------------------------------------------------------------------------

    async def log_event(
        self,
        *,
        type: str,
        users: dict[int, str],
        host_id: int,
        attendees: set[int],
        cohost_id: int | None = None,
        result: str | None = None,
        notes: str | None = None,
        source: str,
        request_id: str | None = None,
    ) -> tuple[int, bool]:
        """Returns (event id, whether it is new). A repeated request_id is not logged twice."""
        async with self.pool.acquire() as conn, conn.transaction():
            await self._upsert(conn, users)
            event_id = await conn.fetchval(
                "INSERT INTO event_logs (request_id, type, host_id, cohost_id, result, notes, source) "
                "VALUES ($1, $2, $3, $4, $5, $6, $7) ON CONFLICT (request_id) DO NOTHING RETURNING id",
                request_id,
                type,
                host_id,
                cohost_id,
                result,
                notes,
                source,
            )
            if event_id is None:
                existing = await conn.fetchval(
                    "SELECT id FROM event_logs WHERE request_id = $1", request_id
                )
                return existing, False
            await conn.executemany(
                "INSERT INTO event_attendees VALUES ($1, $2)", [(event_id, a) for a in sorted(attendees)]
            )
        return event_id, True

    async def event(self, event_id: int) -> asyncpg.Record | None:
        return await self.pool.fetchrow(
            "SELECT e.*, h.username AS host_name, c.username AS cohost_name FROM event_logs e "
            "JOIN members h ON h.roblox_id = e.host_id "
            "LEFT JOIN members c ON c.roblox_id = e.cohost_id WHERE e.id = $1",
            event_id,
        )

    async def event_attendees(self, event_id: int) -> list[asyncpg.Record]:
        return await self.pool.fetch(
            "SELECT m.* FROM event_attendees a JOIN members m USING (roblox_id) "
            "WHERE a.event_id = $1 ORDER BY COALESCE(m.rank, 0) DESC, lower(m.username)",
            event_id,
        )

    async def void_event(self, event_id: int, actor: int) -> bool:
        result = await self.pool.execute(
            "UPDATE event_logs SET voided_at = now(), voided_by = $2 "
            "WHERE id = $1 AND voided_at IS NULL",
            event_id,
            actor,
        )
        return result != "UPDATE 0"

    async def recent_events(self, limit: int = 10) -> list[asyncpg.Record]:
        return await self.pool.fetch(
            "SELECT e.*, m.username AS host_name, "
            "(SELECT COUNT(*) FROM event_attendees a WHERE a.event_id = e.id) AS attendance "
            "FROM event_logs e JOIN members m ON m.roblox_id = e.host_id "
            "ORDER BY e.id DESC LIMIT $1",
            limit,
        )

    async def stats(self, roblox_id: int, *, since_rank: bool) -> Stats:
        row = await self.pool.fetchrow(
            """
            SELECT COUNT(e.id) AS events,
                   COUNT(e.id) FILTER (WHERE e.type = ANY($2::text[])) AS warfare,
                   COUNT(e.id) FILTER (WHERE e.type = 'training') AS trainings,
                   EXTRACT(DAY FROM now() - m.rank_since)::int AS days
            FROM members m
            LEFT JOIN event_attendees a ON a.roblox_id = m.roblox_id
            LEFT JOIN event_logs e ON e.id = a.event_id AND e.voided_at IS NULL
                 AND (NOT $3 OR e.created_at >= m.rank_since)
            WHERE m.roblox_id = $1 GROUP BY m.roblox_id
            """,
            roblox_id,
            list(WARFARE_TYPES),
            since_rank,
        )
        return Stats(**dict(row)) if row else Stats()

    async def hosted(self, roblox_id: int) -> int:
        return await self.pool.fetchval(
            "SELECT COUNT(*) FROM event_logs "
            "WHERE voided_at IS NULL AND (host_id = $1 OR cohost_id = $1)",
            roblox_id,
        )

    async def leaderboard(self, days: int | None, limit: int = 10) -> list[asyncpg.Record]:
        return await self.pool.fetch(
            "SELECT m.username, m.rank, COUNT(*) AS events FROM event_attendees a "
            "JOIN event_logs e ON e.id = a.event_id JOIN members m ON m.roblox_id = a.roblox_id "
            "WHERE e.voided_at IS NULL "
            "AND ($1::int IS NULL OR e.created_at > now() - make_interval(days => $1::int)) "
            "GROUP BY m.roblox_id ORDER BY events DESC, lower(m.username) LIMIT $2",
            days,
            limit,
        )

    # --- promotions -------------------------------------------------------------------------------

    async def open_promotion(self, roblox_id: int, from_rank: int, to_rank: int) -> int | None:
        """None if this person already has a decision pending or made at this rank."""
        return await self.pool.fetchval(
            "INSERT INTO promotions (roblox_id, from_rank, to_rank) VALUES ($1, $2, $3) "
            "ON CONFLICT DO NOTHING RETURNING id",
            roblox_id,
            from_rank,
            to_rank,
        )

    async def promotion(self, promotion_id: int) -> asyncpg.Record | None:
        return await self.pool.fetchrow(
            "SELECT p.*, m.username, m.discord_id FROM promotions p "
            "JOIN members m USING (roblox_id) WHERE p.id = $1",
            promotion_id,
        )

    async def pending_promotions(self, limit: int = 5) -> list[asyncpg.Record]:
        return await self.pool.fetch(
            "SELECT p.*, m.username, m.discord_id FROM promotions p JOIN members m USING (roblox_id) "
            "WHERE p.status = 'pending' ORDER BY p.id LIMIT $1",
            limit,
        )

    async def review_promotion(self, promotion_id: int, status: str, actor: int) -> bool:
        """False if somebody else already decided it."""
        result = await self.pool.execute(
            "UPDATE promotions SET status = $2, reviewed_by = $3, reviewed_at = now() "
            "WHERE id = $1 AND status = 'pending'",
            promotion_id,
            status,
            actor,
        )
        return result != "UPDATE 0"

    async def reopen_promotion(self, promotion_id: int) -> None:
        await self.pool.execute(
            "UPDATE promotions SET status = 'pending', reviewed_by = NULL, reviewed_at = NULL "
            "WHERE id = $1 AND status = 'approved'",
            promotion_id,
        )

    # --- background checks ------------------------------------------------------------------------

    async def check(self, check_id: int) -> asyncpg.Record | None:
        return await self.pool.fetchrow(
            "SELECT c.*, m.username, m.discord_id, m.rank FROM background_checks c "
            "JOIN members m USING (roblox_id) WHERE c.id = $1",
            check_id,
        )

    async def open_check(self, roblox_id: int) -> asyncpg.Record:
        """The person's current check, starting one if there is none."""
        await self.pool.execute(
            "INSERT INTO background_checks (roblox_id) VALUES ($1) ON CONFLICT DO NOTHING", roblox_id
        )
        return await self.pool.fetchrow(
            "SELECT * FROM background_checks WHERE roblox_id = $1 AND status <> 'closed'", roblox_id
        )

    async def close_check(self, roblox_id: int, outcome: str) -> int | None:
        """Finish whatever check is open. Returns its id."""
        return await self.pool.fetchval(
            "UPDATE background_checks SET status = 'closed', outcome = $2 "
            "WHERE roblox_id = $1 AND status <> 'closed' RETURNING id",
            roblox_id,
            outcome,
        )

    async def review_check(
        self, check_id: int, approve: bool, actor: int, reason: str | None = None
    ) -> bool:
        """False if it was already decided. A denial can still be turned into an approval."""
        result = await self.pool.execute(
            "UPDATE background_checks SET status = $2, reviewed_by = $3, reason = $4 "
            "WHERE id = $1 AND status = ANY($5::text[])",
            check_id,
            "approved" if approve else "denied",
            actor,
            reason,
            ["pending", "denied"] if approve else ["pending"],
        )
        return result != "UPDATE 0"

    async def set_check_message(self, check_id: int, facts: str, channel_id: int, message_id: int) -> None:
        await self.pool.execute(
            "UPDATE background_checks SET facts = $2, channel_id = $3, message_id = $4 WHERE id = $1",
            check_id,
            facts,
            channel_id,
            message_id,
        )

    # --- medals -----------------------------------------------------------------------------------

    async def medals(self) -> list[asyncpg.Record]:
        return await self.pool.fetch(
            "SELECT d.*, (SELECT COUNT(*) FROM medal_awards a WHERE a.medal_id = d.id) AS holders "
            "FROM medals d ORDER BY lower(d.name)"
        )

    async def create_medal(self, name: str, emoji: str, description: str) -> bool:
        result = await self.pool.execute(
            "INSERT INTO medals (name, emoji, description) VALUES ($1, $2, $3) ON CONFLICT DO NOTHING",
            name,
            emoji,
            description,
        )
        return result != "INSERT 0 0"

    async def medal(self, name: str) -> asyncpg.Record | None:
        return await self.pool.fetchrow("SELECT * FROM medals WHERE lower(name) = lower($1)", name)

    async def delete_medal(self, medal_id: int) -> None:
        await self.pool.execute("DELETE FROM medals WHERE id = $1", medal_id)

    async def award_medal(self, medal_id: int, roblox_id: int, reason: str | None, actor: int) -> bool:
        result = await self.pool.execute(
            "INSERT INTO medal_awards (medal_id, roblox_id, reason, awarded_by) "
            "VALUES ($1, $2, $3, $4) ON CONFLICT DO NOTHING",
            medal_id,
            roblox_id,
            reason,
            actor,
        )
        return result != "INSERT 0 0"

    async def revoke_medal(self, medal_id: int, roblox_id: int) -> bool:
        result = await self.pool.execute(
            "DELETE FROM medal_awards WHERE medal_id = $1 AND roblox_id = $2", medal_id, roblox_id
        )
        return result != "DELETE 0"

    async def member_medals(self, roblox_id: int) -> list[asyncpg.Record]:
        return await self.pool.fetch(
            "SELECT d.name, d.emoji, d.description, a.reason, a.awarded_at FROM medal_awards a "
            "JOIN medals d ON d.id = a.medal_id WHERE a.roblox_id = $1 ORDER BY a.awarded_at",
            roblox_id,
        )

    # --- audit ------------------------------------------------------------------------------------

    async def audit(self, actor: int | None, action: str, detail: str) -> None:
        await self.pool.execute(
            "INSERT INTO audit_log (actor_id, action, detail) VALUES ($1, $2, $3)", actor, action, detail
        )
