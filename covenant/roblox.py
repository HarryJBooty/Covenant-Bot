"""Everything that talks to Roblox."""

import asyncio
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime

import aiohttp

from .ranks import BASE_ROLE_ID, MAIN_GROUP_ID, highest_rank


class RobloxError(Exception):
    """Roblox could not be reached or refused. Never treat this as 'not in the group'."""


@dataclass(frozen=True)
class RobloxUser:
    id: int
    name: str


@dataclass(frozen=True)
class GroupMember:
    id: int
    name: str
    rank: int


@dataclass(frozen=True)
class Membership:
    rank: int  # highest real rank in the main group, 0 if they have none
    groups: frozenset[int]  # every group they are in

    @property
    def pending(self) -> bool:
        """In the main group, but not given a rank yet."""
        return self.rank == 0 and MAIN_GROUP_ID in self.groups


def role_rank(role: dict) -> int:
    return 0 if role["id"] == BASE_ROLE_ID else role["rank"]


class RobloxClient:
    """Public lookups. These need no API key."""

    def __init__(self, session: aiohttp.ClientSession):
        self.session = session

    async def _json(self, method: str, url: str, **kwargs) -> dict:
        problem = ""
        for attempt in range(3):
            try:
                async with self.session.request(
                    method, url, timeout=aiohttp.ClientTimeout(total=10), **kwargs
                ) as response:
                    if response.status == 200:
                        return await response.json()
                    problem = f"HTTP {response.status}"
                    if response.status != 429 and response.status < 500:
                        break
            except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as error:
                problem = type(error).__name__
            if attempt < 2:
                await asyncio.sleep(1.5 * 2**attempt)
        raise RobloxError(f"{url.split('?')[0]}: {problem}")

    async def membership(self, user_id: int) -> Membership:
        data = await self._json("GET", f"https://groups.roblox.com/v2/users/{user_id}/groups/roles")
        if not isinstance(data.get("data"), list):
            raise RobloxError("unexpected group response")
        ranks: dict[int, list[int]] = defaultdict(list)
        for entry in data["data"]:
            ranks[entry["group"]["id"]].append(role_rank(entry["role"]))
        return Membership(highest_rank(ranks.get(MAIN_GROUP_ID, ())), frozenset(ranks))

    async def group_members(self) -> list[GroupMember]:
        """Everyone in the main group."""
        names: dict[int, str] = {}
        ranks: dict[int, list[int]] = defaultdict(list)
        cursor = ""
        while True:
            data = await self._json(
                "GET",
                f"https://groups.roblox.com/v1/groups/{MAIN_GROUP_ID}/users",
                params={"limit": "100", "sortOrder": "Asc", "cursor": cursor},
            )
            for entry in data["data"]:
                user = entry["user"]
                names[user["userId"]] = user["username"]
                ranks[user["userId"]].append(role_rank(entry["role"]))
            cursor = data.get("nextPageCursor")
            if not cursor:
                return [GroupMember(i, name, highest_rank(ranks[i])) for i, name in names.items()]

    async def users_by_id(self, user_ids: list[int]) -> dict[int, RobloxUser]:
        found: dict[int, RobloxUser] = {}
        for start in range(0, len(user_ids), 100):
            data = await self._json(
                "POST",
                "https://users.roblox.com/v1/users",
                json={"userIds": user_ids[start : start + 100], "excludeBannedUsers": False},
            )
            found.update({u["id"]: RobloxUser(u["id"], u["name"]) for u in data["data"]})
        return found

    async def users_by_name(self, names: list[str]) -> dict[str, RobloxUser]:
        """Keyed by the lower-cased name that was asked for."""
        if not names:
            return {}
        data = await self._json(
            "POST",
            "https://users.roblox.com/v1/usernames/users",
            json={"usernames": names[:100], "excludeBannedUsers": False},
        )
        return {u["requestedUsername"].lower(): RobloxUser(u["id"], u["name"]) for u in data["data"]}

    async def account_facts(self, user_id: int) -> dict:
        """Public details for a background check. Anything Roblox won't say is left out."""
        facts: dict = {}
        try:
            user = await self._json("GET", f"https://users.roblox.com/v1/users/{user_id}")
            facts["created"] = datetime.fromisoformat(user["created"])
        except (RobloxError, KeyError, ValueError):
            pass
        try:
            url = f"https://users.roblox.com/v1/users/{user_id}/username-history?limit=10&sortOrder=Desc"
            facts["old_names"] = [entry["name"] for entry in (await self._json("GET", url))["data"]]
        except (RobloxError, KeyError):
            pass
        try:
            url = f"https://friends.roblox.com/v1/users/{user_id}/friends/count"
            facts["friends"] = (await self._json("GET", url))["count"]
        except (RobloxError, KeyError):
            pass
        try:
            facts["groups"] = len((await self.membership(user_id)).groups)
        except RobloxError:
            pass
        return facts

    async def headshot(self, user_id: int) -> str | None:
        try:
            data = await self._json(
                "GET",
                "https://thumbnails.roblox.com/v1/users/avatar-headshot"
                f"?userIds={user_id}&size=150x150&format=Png",
            )
            return data["data"][0]["imageUrl"] or None
        except (RobloxError, LookupError):
            return None


class GroupRanker:
    """Changes ranks in the Roblox group through Open Cloud.

    Framework only. It stays off until AUTO_RANK_ENABLED and ROBLOX_API_KEY are set, and has not been
    run against the real group: check the response field names below when connecting it. Members can
    hold several roles, so a promotion adds the new role first and then removes the old one; a failure
    halfway leaves them with both, never with neither.
    """

    BASE = "https://apis.roblox.com/cloud/v2"

    def __init__(self, session: aiohttp.ClientSession, api_key: str, enabled: bool):
        self.session = session
        self.api_key = api_key
        self.enabled = enabled and bool(api_key)

    async def _call(self, method: str, path: str, **kwargs) -> dict:
        try:
            async with self.session.request(
                method,
                f"{self.BASE}/{path}",
                headers={"x-api-key": self.api_key},
                timeout=aiohttp.ClientTimeout(total=15),
                **kwargs,
            ) as response:
                if response.status != 200:
                    raise RobloxError(f"Open Cloud returned HTTP {response.status}")
                return await response.json()
        except (aiohttp.ClientError, asyncio.TimeoutError) as error:
            raise RobloxError(f"Open Cloud: {type(error).__name__}") from error

    async def _role_paths(self) -> dict[int, str]:
        paths: dict[int, str] = {}
        token = ""
        while True:
            params = {"maxPageSize": "20", **({"pageToken": token} if token else {})}
            data = await self._call("GET", f"groups/{MAIN_GROUP_ID}/roles", params=params)
            for role in data.get("groupRoles", []):
                # The base "Member" role shares rank 1 with Species Minor III.
                if role.get("displayName") != "Member":
                    paths[role["rank"]] = role["path"]
            token = data.get("nextPageToken", "")
            if not token:
                return paths

    async def change_rank(self, user_id: int, from_rank: int, to_rank: int) -> None:
        if not self.enabled:
            raise RobloxError("Automatic ranking is not switched on")
        paths = await self._role_paths()
        if to_rank not in paths or from_rank not in paths:
            raise RobloxError("That rank was not found in the group")
        data = await self._call(
            "GET",
            f"groups/{MAIN_GROUP_ID}/memberships",
            params={"filter": f"user == 'users/{user_id}'", "maxPageSize": "10"},
        )
        memberships = data.get("groupMemberships", [])
        if not memberships:
            raise RobloxError("They are not in the group")
        path = memberships[0]["path"]
        await self._call("POST", f"{path}:assignRole", json={"role": paths[to_rank]})
        await self._call("POST", f"{path}:unassignRole", json={"role": paths[from_rank]})
