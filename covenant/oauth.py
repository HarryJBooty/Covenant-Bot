"""Sign in with Roblox.

Framework only: nothing calls this yet. Once the Roblox app is approved it still needs:
  * a /oauth/callback route in web.py
  * a state store that ties each attempt to one Discord account, used once, expiring in minutes
  * proof that the person in the browser owns that Discord account (Discord's own login). Without it,
    sending someone else your link would attach THEIR Roblox account to YOUR Discord.
"""

import base64
import hashlib
from urllib.parse import urlencode

import aiohttp

from .config import Config
from .roblox import RobloxError, RobloxUser

BASE = "https://apis.roblox.com/oauth/v1"


def is_ready(config: Config) -> bool:
    return config.oauth_enabled and all(
        (config.oauth_client_id, config.oauth_client_secret, config.oauth_redirect_url)
    )


def authorize_url(config: Config, state: str, code_verifier: str) -> str:
    digest = hashlib.sha256(code_verifier.encode()).digest()
    query = {
        "client_id": config.oauth_client_id,
        "redirect_uri": config.oauth_redirect_url,
        "scope": "openid profile",
        "response_type": "code",
        "state": state,
        "code_challenge": base64.urlsafe_b64encode(digest).rstrip(b"=").decode(),
        "code_challenge_method": "S256",
    }
    return f"{BASE}/authorize?{urlencode(query)}"


async def fetch_user(
    session: aiohttp.ClientSession, config: Config, code: str, code_verifier: str
) -> RobloxUser:
    form = {
        "grant_type": "authorization_code",
        "code": code,
        "code_verifier": code_verifier,
        "client_id": config.oauth_client_id,
        "client_secret": config.oauth_client_secret,
    }
    async with session.post(f"{BASE}/token", data=form) as response:
        if response.status != 200:
            raise RobloxError(f"token exchange returned HTTP {response.status}")
        token = (await response.json())["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    async with session.get(f"{BASE}/userinfo", headers=headers) as response:
        if response.status != 200:
            raise RobloxError(f"userinfo returned HTTP {response.status}")
        info = await response.json()
    return RobloxUser(int(info["sub"]), info["preferred_username"])
