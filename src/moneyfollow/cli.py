"""`moneyfollow` entry point: run the web app and the watcher in one process."""

import logging

import uvicorn

from .app import create_app
from .config import Settings
from .discord import allowed_mentions


def main() -> None:
    settings = Settings.from_env()  # fail fast on missing config
    try:
        allowed_mentions(settings.discord_mention.strip())
    except ValueError as e:
        raise SystemExit(str(e)) from None
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)
    uvicorn.run(
        create_app(),
        host=settings.host,
        port=settings.port,
        log_level="warning",
    )


if __name__ == "__main__":
    main()
