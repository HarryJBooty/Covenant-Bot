"""Environment settings. Everything secret comes from here and nowhere else."""

import os
from dataclasses import dataclass


def _flag(name: str) -> bool:
    return os.getenv(name, "").strip().lower() in ("1", "true", "yes", "on")


@dataclass(frozen=True)
class Config:
    discord_token: str
    database_url: str
    guild_id: int | None = None
    port: int = 8080
    game_api_key: str = ""
    verify_game_url: str = ""
    auto_rank_enabled: bool = False
    roblox_api_key: str = ""
    oauth_enabled: bool = False
    oauth_client_id: str = ""
    oauth_client_secret: str = ""
    oauth_redirect_url: str = ""

    @classmethod
    def from_env(cls) -> "Config":
        missing = [n for n in ("DISCORD_TOKEN", "DATABASE_URL") if not os.getenv(n)]
        if missing:
            raise RuntimeError(f"Missing environment variable(s): {', '.join(missing)}")
        guild = os.getenv("GUILD_ID", "").strip()
        return cls(
            discord_token=os.environ["DISCORD_TOKEN"].strip(),
            database_url=os.environ["DATABASE_URL"].strip(),
            guild_id=int(guild) if guild else None,
            port=int(os.getenv("PORT") or 8080),
            game_api_key=os.getenv("GAME_API_KEY", "").strip(),
            verify_game_url=os.getenv("VERIFY_GAME_URL", "").strip(),
            auto_rank_enabled=_flag("AUTO_RANK_ENABLED"),
            roblox_api_key=os.getenv("ROBLOX_API_KEY", "").strip(),
            oauth_enabled=_flag("OAUTH_ENABLED"),
            oauth_client_id=os.getenv("ROBLOX_CLIENT_ID", "").strip(),
            oauth_client_secret=os.getenv("ROBLOX_CLIENT_SECRET", "").strip(),
            oauth_redirect_url=os.getenv("OAUTH_REDIRECT_URL", "").strip(),
        )
