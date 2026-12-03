"""Discord webhook delivery."""

import asyncio
from typing import Any

import httpx

MAX_CONTENT = 2000


def format_alert(alert: dict[str, Any]) -> str:
    head = f"**@{alert['handle']}** {alert['kind']}"
    quoted = (
        "\n".join(f"> {line}" for line in alert["text"].splitlines())
        or "> (no text)"
    )
    room = MAX_CONTENT - len(head) - len(alert["url"]) - 2
    if len(quoted) > room:
        quoted = quoted[: room - 1] + "…"
    return f"{head}\n{quoted}\n{alert['url']}"


class DiscordNotifier:
    def __init__(self, webhook_url: str):
        self._url = webhook_url
        # Discord rejects default library user agents.
        self._http = httpx.AsyncClient(
            headers={"User-Agent": "moneyfollow/0.1"}, timeout=30
        )

    async def aclose(self) -> None:
        await self._http.aclose()

    async def send(self, content: str) -> None:
        payload = {
            "content": content[:MAX_CONTENT],
            "allowed_mentions": {"parse": []},
        }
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
