import pytest

from moneyfollow.discord import (
    MAX_CONTENT,
    DiscordNotifier,
    allowed_mentions,
    format_alert,
)


def test_allowed_mentions_only_permits_the_configured_target() -> None:
    assert allowed_mentions("") == {"parse": []}
    assert allowed_mentions("@here") == {"parse": ["everyone"]}
    assert allowed_mentions("<@123>") == {"parse": [], "users": ["123"]}
    assert allowed_mentions("<@&456>") == {"parse": [], "roles": ["456"]}
    with pytest.raises(ValueError, match="DISCORD_MENTION"):
        allowed_mentions("@tomzbench")


def test_payload_prefixes_mention_and_keeps_the_link() -> None:
    alert = {
        "handle": "cloudflare",
        "kind": "posted",
        "text": "x" * 5000,
        "url": "https://x.com/cloudflare/status/1",
    }
    payload = DiscordNotifier("http://discord.invalid", "<@123>").payload(
        format_alert(alert)
    )
    assert payload["content"].startswith("<@123>\n**@cloudflare** posted")
    assert payload["content"].endswith(alert["url"])
    assert len(payload["content"]) <= MAX_CONTENT
    assert payload["allowed_mentions"] == {"parse": [], "users": ["123"]}


def test_payload_without_mention_pings_nobody() -> None:
    payload = DiscordNotifier("http://discord.invalid").payload("hi @everyone")
    assert payload == {
        "content": "hi @everyone",
        "allowed_mentions": {"parse": []},
    }
