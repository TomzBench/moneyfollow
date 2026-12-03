from collections.abc import AsyncGenerator, Iterator
from pathlib import Path
from typing import Any

import pytest

from moneyfollow.config import Settings
from moneyfollow.db import Store
from moneyfollow.service import Watcher
from moneyfollow.xapi import XUserNotFound

JSON = dict[str, Any]


class FakeX:
    def __init__(self) -> None:
        self.users = {"eastdakota": "111", "cloudflare": "222"}
        self.rules: list[JSON] = []
        self.timelines: dict[str, list[JSON]] = {}
        self.timeline_calls: list[tuple[str, str]] = []
        self.fail_rules = False
        self._next_rule_id = 1

    async def get_user(self, username: str) -> JSON:
        for name, user_id in self.users.items():
            if name.lower() == username.lower():
                return {"id": user_id, "username": name}
        raise XUserNotFound(username)

    async def timeline(self, user_id: str, since_id: str) -> list[JSON]:
        self.timeline_calls.append((user_id, since_id))
        return [
            t
            for t in self.timelines.get(user_id, [])
            if int(t["id"]) > int(since_id)
        ]

    async def list_rules(self) -> list[JSON]:
        if self.fail_rules:
            raise RuntimeError("rules endpoint down")
        return list(self.rules)

    async def add_rules(self, rules: list[JSON]) -> None:
        for rule in rules:
            self.rules.append({"id": str(self._next_rule_id), **rule})
            self._next_rule_id += 1

    async def delete_rules(self, ids: list[str]) -> None:
        self.rules = [r for r in self.rules if r["id"] not in ids]

    async def stream(self) -> AsyncGenerator[JSON | None, None]:
        yield None


class FakeNotifier:
    def __init__(self) -> None:
        self.sent: list[str] = []
        self.fail = False

    async def send(self, content: str) -> None:
        if self.fail:
            raise RuntimeError("discord down")
        self.sent.append(content)


@pytest.fixture
def x() -> FakeX:
    return FakeX()


@pytest.fixture
def notifier() -> FakeNotifier:
    return FakeNotifier()


@pytest.fixture
def watcher(
    tmp_path: Path, x: FakeX, notifier: FakeNotifier
) -> Iterator[Watcher]:
    settings = Settings(
        x_bearer_token="t",
        discord_webhook_url="http://discord.invalid",
        db_path=str(tmp_path / "t.db"),
    )
    w = Watcher(Store(settings.db_path), x, notifier, settings)
    yield w
    w.store.close()
