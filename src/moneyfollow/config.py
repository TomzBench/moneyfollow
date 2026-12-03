"""Settings, read from the environment with ./.env as a fallback."""

import os
from dataclasses import dataclass
from pathlib import Path


def load_dotenv(path: Path = Path(".env")) -> None:
    if not path.exists():
        return
    for raw in path.read_text().splitlines():
        line = raw.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip("\"'"))


@dataclass(frozen=True)
class Settings:
    x_bearer_token: str
    discord_webhook_url: str
    # Prefixed to every alert so Discord pushes it: @here, @everyone,
    # <@USER_ID> or <@&ROLE_ID>. Empty pings nobody.
    discord_mention: str = ""
    db_path: str = "moneyfollow.db"
    host: str = "127.0.0.1"
    port: int = 8787
    # Alert on replies to other people. Self-reply threads are always alerted.
    include_replies: bool = False
    # After downtime, only catch up on posts newer than this many hours.
    catchup_max_hours: int = 24

    @classmethod
    def from_env(cls) -> "Settings":
        load_dotenv()
        env = os.environ
        required = ("X_BEARER_TOKEN", "DISCORD_WEBHOOK_URL")
        missing = [k for k in required if not env.get(k)]
        if missing:
            raise SystemExit(
                f"Missing required setting(s): {', '.join(missing)} "
                "(set them in .env)"
            )
        return cls(
            x_bearer_token=env["X_BEARER_TOKEN"],
            discord_webhook_url=env["DISCORD_WEBHOOK_URL"],
            discord_mention=env.get("DISCORD_MENTION", ""),
            db_path=env.get("MONEYFOLLOW_DB", cls.db_path),
            host=env.get("MONEYFOLLOW_HOST", cls.host),
            port=int(env.get("MONEYFOLLOW_PORT", cls.port)),
            include_replies=env.get("INCLUDE_REPLIES", "0") == "1",
            catchup_max_hours=int(
                env.get("CATCHUP_MAX_HOURS", cls.catchup_max_hours)
            ),
        )
