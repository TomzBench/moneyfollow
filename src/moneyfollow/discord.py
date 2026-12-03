"""Discord webhook delivery."""

import asyncio
import re
from typing import Any

import httpx

MAX_CONTENT = 2000
# Room kept free in every alert for the optional mention prefix.
MENTION_RESERVE = 40

_USER_MENTION = re.compile(r"^<@!?(\d+)>$")
_ROLE_MENTION = re.compile(r"^<@&(\d+)>$")


def format_alert(alert: dict[str, Any]) -> str:
    head = f"**@{alert['handle']}** {alert['kind']}"
    quoted = (
        "\n".join(f"> {line}" for line in alert["text"].splitlines())
        or "> (no text)"
    )
    limit = MAX_CONTENT - MENTION_RESERVE
    room = limit - len(head) - len(alert["url"]) - 2
    if len(quoted) > room:
        quoted = quoted[: room - 1] + "…"
    return f"{head}\n{quoted}\n{alert['url']}"


def allowed_mentions(mention: str) -> dict[str, list[str]]:
    """Let only the configured mention ping; never anything in post text."""
    if mention in ("@here", "@everyone"):
        return {"parse": ["everyone"]}
    if match := _USER_MENTION.match(mention):
        return {"parse": [], "users": [match.group(1)]}
    if match := _ROLE_MENTION.match(mention):
        return {"parse": [], "roles": [match.group(1)]}
    if mention:
        raise ValueError(
            "DISCORD_MENTION must be @here, @everyone, <@USER_ID> or "
            f"<@&ROLE_ID>, where the ID is the numeric Discord ID (not a "
            f"name). Got {mention!r}"
        )
    return {"parse": []}


class DiscordNotifier:
    def __init__(self, webhook_url: str, mention: str = ""):
        self._url = webhook_url
        self._mention = mention.strip()
        self._allowed_mentions = allowed_mentions(self._mention)
        # Discord rejects default library user agents.
        self._http = httpx.AsyncClient(
            headers={"User-Agent": "moneyfollow/0.1"}, timeout=30
        )

    async def aclose(self) -> None:
        await self._http.aclose()

    def payload(self, content: str) -> dict[str, Any]:
        if self._mention:
            content = f"{self._mention}\n{content}"
        return {
            "content": content[:MAX_CONTENT],
            "allowed_mentions": self._allowed_mentions,
        }

    async def send(self, content: str) -> None:
        payload = self.payload(content)
        for _ in range(5):
            resp = await self._http.post(self._url, json=payload)
            if resp.status_code == 429:
                try:
                    wait = float(resp.json().get("retry_after", 2))
                except ValueError:
                    wait = 2.0
                await asyncio.sleep(wait + 0.5)
                continue
            resp.raise_for_status()
            return
        raise RuntimeError("Discord kept rate limiting")
