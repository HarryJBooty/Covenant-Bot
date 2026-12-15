"""The small HTTP API the Roblox games call. Every /v1 route needs the shared key."""

import hmac
import logging
import re
import time
from collections import defaultdict, deque

from aiohttp import web

from .ranks import Tier, rank_name
from .requirements import EVENT_TYPES, RESULTS
from .roblox import RobloxError
from .service import Service, ServiceError

log = logging.getLogger(__name__)

KEY_HEADER = "X-Covenant-Key"
MAX_ATTENDEES = 200
VERIFIED_TEXT = {
    "ranked": "Your Discord roles are ready.",
    "pending": "Next is a background check. If you pass, your roles are given automatically.",
    "denied": "Your background check was already reviewed. Speak to the Inquisition.",
    "outside": "Now join the Covenant group on Roblox to start your background check.",
    "later": "Roblox is slow right now, so your roles will follow in a few minutes.",
}
CODE_TRIES = 8  # wrong codes per account...
CODE_WINDOW = 600  # ...per this many seconds


class BadRequest(Exception):
    pass


class RateLimiter:
    def __init__(self, limit: int, window: float):
        self.limit, self.window = limit, window
        self._hits: dict[int, deque[float]] = defaultdict(deque)

    def blocked(self, key: int) -> bool:
        hits = self._hits.get(key)
        if hits is None:
            return False
        while hits and hits[0] < time.monotonic() - self.window:
            hits.popleft()
        if not hits:
            del self._hits[key]
            return False
        return len(hits) >= self.limit

    def hit(self, key: int) -> None:
        self._hits[key].append(time.monotonic())


def user_id(value, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 0 < value < 2**53:
        raise BadRequest(f"{name} must be a Roblox user id")
    return value


def reply(status: int = 200, **data) -> web.Response:
    return web.json_response({"ok": status == 200, **data}, status=status)


async def body(request: web.Request) -> dict:
    try:
        data = await request.json()
    except ValueError as error:
        raise BadRequest("The request was not valid JSON") from error
    if not isinstance(data, dict):
        raise BadRequest("Expected a JSON object")
    return data


def create_app(service: Service, api_key: str) -> web.Application:
    failures = RateLimiter(CODE_TRIES, CODE_WINDOW)

    @web.middleware
    async def guard(request: web.Request, handler):
        if request.path.startswith("/v1/"):
            if not api_key:
                return reply(503, error="The game connection has not been set up yet")
            given = request.headers.get(KEY_HEADER, "")
            if not hmac.compare_digest(given.encode(), api_key.encode()):
                return reply(401, error="Wrong key")
        try:
            return await handler(request)
        except BadRequest as error:
            return reply(400, error=str(error))
        except ServiceError as error:
            return reply(422, error=str(error))
        except RobloxError as error:
            log.warning("%s failed, Roblox unavailable: %s", request.path, error)
            return reply(503, error="Roblox isn't responding. Try again in a minute.")

    async def health(_request: web.Request) -> web.Response:
        return reply()

    async def read_code(request: web.Request) -> tuple[dict, int, str]:
        data = await body(request)
        roblox_id = user_id(data.get("robloxId"), "robloxId")
        if failures.blocked(roblox_id):
            raise ServiceError("Too many wrong codes. Wait 10 minutes and try again.")
        code = data.get("code")
        if not isinstance(code, str) or not re.fullmatch(r"[0-9]{6}", code):
            raise BadRequest("A code is 6 digits")
        return data, roblox_id, code

    def wrong_code(roblox_id: int) -> ServiceError:
        failures.hit(roblox_id)
        return ServiceError("That code is wrong or has expired. Use /verify in Discord for a new one.")

    async def verify_lookup(request: web.Request) -> web.Response:
        """Who a code belongs to, so the player can check before anything is linked."""
        _, roblox_id, code = await read_code(request)
        row = await service.db.find_code(code)
        if row is None:
            raise wrong_code(roblox_id)
        return reply(discordName=row["discord_name"])

    async def verify_confirm(request: web.Request) -> web.Response:
        _, roblox_id, code = await read_code(request)
        user = (await service.roblox.users_by_id([roblox_id])).get(roblox_id)
        if user is None:
            raise ServiceError("Roblox doesn't recognise your account.")
        row = await service.db.take_code(code)
        if row is None:
            raise wrong_code(roblox_id)
        report = await service.link(row["discord_id"], roblox_id, user.name, "game")
        state = report.state if report else "later"
        service.spawn(service.announce_verified(row["discord_id"], row["channel_id"], user.name, state))
        return reply(
            message=VERIFIED_TEXT[state],
            discordName=row["discord_name"],
            rank=rank_name(report.rank) if report else None,
            nickname=report.nickname if report else None,
        )

    async def host(request: web.Request) -> web.Response:
        roblox_id = user_id(int(request.match_info["id"]), "id")
        membership = await service.roblox.membership(roblox_id)
        return reply(canLog=membership.rank >= Tier.OFFICER, eventTypes=EVENT_TYPES, results=RESULTS)

    async def events(request: web.Request) -> web.Response:
        data = await body(request)
        host_id = user_id(data.get("hostId"), "hostId")
        cohost_id = data.get("cohostId")
        if cohost_id is not None:
            cohost_id = user_id(cohost_id, "cohostId")
        if data.get("type") not in EVENT_TYPES:
            raise BadRequest("Unknown event type")
        if data.get("result") is not None and data["result"] not in RESULTS:
            raise BadRequest("Unknown result")
        request_id = data.get("requestId")
        if not isinstance(request_id, str) or not 8 <= len(request_id) <= 64:
            raise BadRequest("requestId must be 8 to 64 characters")
        raw = data.get("attendees")
        if not isinstance(raw, list) or not 1 <= len(raw) <= MAX_ATTENDEES:
            raise BadRequest(f"Choose between 1 and {MAX_ATTENDEES} attendees")
        attendees = {user_id(a, "attendees") for a in raw}

        # The game checks too, but the decision is made here, from Roblox's own record.
        membership = await service.roblox.membership(host_id)
        if membership.rank < Tier.OFFICER:
            return reply(403, error="Only officers can log events")
        event_id, new, count = await service.record_event(
            type=data["type"],
            host_id=host_id,
            cohost_id=cohost_id,
            attendees=attendees,
            result=data.get("result"),
            source="game",
            request_id=request_id,
        )
        return reply(eventId=event_id, duplicate=not new, attendance=count)

    app = web.Application(middlewares=[guard], client_max_size=64 * 1024)
    app.router.add_get("/health", health)
    app.router.add_post("/v1/verify/lookup", verify_lookup)
    app.router.add_post("/v1/verify/confirm", verify_confirm)
    app.router.add_get(r"/v1/host/{id:\d{1,16}}", host)
    app.router.add_post("/v1/events", events)
    return app
