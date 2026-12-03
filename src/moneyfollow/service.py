"""The watcher: keeps stream rules in sync with the account list, ingests posts
from the filtered stream, catches up after downtime, and delivers alerts."""

import asyncio
import contextlib
import logging
import re
import time
from collections.abc import AsyncGenerator
from dataclasses import dataclass
from typing import Any, Protocol

import httpx

from .config import Settings
from .db import Account, Store, now_iso
from .discord import format_alert
from .xapi import XError

log = logging.getLogger("moneyfollow")

RULE_TAG = "moneyfollow"
RULE_MAX_LEN = 1024
HANDLE_RE = re.compile(r"^[A-Za-z0-9_]{1,15}$")
TWITTER_EPOCH_MS = 1288834974657

JSON = dict[str, Any]


class XApi(Protocol):
    async def get_user(self, username: str) -> JSON: ...
    async def timeline(self, user_id: str, since_id: str) -> list[JSON]: ...
    async def list_rules(self) -> list[JSON]: ...
    async def add_rules(self, rules: list[JSON]) -> None: ...
    async def delete_rules(self, ids: list[str]) -> None: ...
    def stream(self) -> AsyncGenerator[JSON | None, None]: ...


class Notifier(Protocol):
    async def send(self, content: str) -> None: ...


class InvalidHandle(ValueError):
    pass


class AccountExists(Exception):
    pass


def snowflake_at(unix_seconds: float) -> str:
    """The smallest post id that could have been created at this time."""
    return str(max(int(unix_seconds * 1000) - TWITTER_EPOCH_MS, 0) << 22)


def build_rules(usernames: list[str]) -> list[str]:
    """Pack `from:` terms into as few stream rules as fit the length limit."""
    rules: list[str] = []
    current = ""
    for name in sorted(usernames, key=str.lower):
        term = f"from:{name}"
        candidate = f"{current} OR {term}" if current else term
        if len(candidate) > RULE_MAX_LEN:
            rules.append(current)
            current = term
        else:
            current = candidate
    if current:
        rules.append(current)
    return rules


def kind_of(tweet: JSON) -> str:
    types = {r["type"] for r in tweet.get("referenced_tweets", [])}
    if "retweeted" in types:
        return "reposted"
    if "replied_to" in types:
        return "replied"
    if "quoted" in types:
        return "quoted"
    return "posted"


@dataclass
class Backoff:
    """Reconnect delays, following X's guidance per failure type."""

    network: float = 0.0  # linear, +250ms, max 16s
    http: float = 5.0  # exponential, max 320s
    rate_limit: float = 60.0  # exponential

    def reset(self) -> None:
        self.network, self.http, self.rate_limit = 0.0, 5.0, 60.0

    def next_delay(self, error: Exception) -> float:
        if isinstance(error, XError) and error.status == 429:
            delay = self.rate_limit
            self.rate_limit = min(delay * 2, 900)
        elif isinstance(error, httpx.TransportError | httpx.StreamError):
            delay = self.network
            self.network = min(delay + 0.25, 16)
        else:
            delay = self.http
            self.http = min(delay * 2, 320)
        return delay


class Watcher:
    def __init__(
        self, store: Store, x: XApi, notifier: Notifier, settings: Settings
    ):
        self.store = store
        self.x = x
        self.notifier = notifier
        self.settings = settings
        self.status: dict[str, str | None] = {
            "state": "stopped",
            "since": now_iso(),
            "last_error": None,
            "last_post_at": None,
        }
        self._rules_lock = asyncio.Lock()
        self._rules_dirty = False
        self._deliver = asyncio.Event()
        self._tasks: list[asyncio.Task[None]] = []
        self._catchup: asyncio.Task[None] | None = None

    # lifecycle

    def start(self) -> None:
        self._tasks = [
            asyncio.create_task(self._stream_loop(), name="stream"),
            asyncio.create_task(self._delivery_loop(), name="delivery"),
        ]

    async def stop(self) -> None:
        tasks = self._tasks + ([self._catchup] if self._catchup else [])
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self._set_state("stopped")

    def _set_state(self, state: str, error: str | None = None) -> None:
        if state != self.status["state"]:
            self.status["since"] = now_iso()
        self.status["state"] = state
        if error is not None:
            self.status["last_error"] = f"{now_iso()} {error}"

    # accounts

    async def add_account(self, handle: str) -> Account:
        handle = handle.strip().lstrip("@")
        if not HANDLE_RE.match(handle):
            raise InvalidHandle(handle)
        if self.store.get_account(handle):
            raise AccountExists(handle)
        user = await self.x.get_user(handle)
        # Start the cursor at "now" so nothing older is ever alerted or billed.
        account = self.store.add_account(
            user["username"], user["id"], snowflake_at(time.time())
        )
        try:
            await self.sync_rules()
        except Exception:
            self.store.remove_account(account.handle)
            raise
        log.info("following @%s", account.username)
        return account

    async def remove_account(self, handle: str) -> bool:
        if not self.store.remove_account(handle.strip().lstrip("@")):
            return False
        try:
            await self.sync_rules()
        except Exception as e:
            # The account is gone locally; its posts are ignored until the
            # stream loop manages to drop the rule.
            self._rules_dirty = True
            log.warning("rule sync after removal failed, will retry: %s", e)
        return True

    async def sync_rules(self) -> None:
        """Make our tagged stream rules match the account list.

        Rules without our tag are left alone.
        """
        async with self._rules_lock:
            accounts = self.store.list_accounts()
            desired = set(build_rules([a.username for a in accounts]))
            rules = await self.x.list_rules()
            ours = [r for r in rules if r.get("tag") == RULE_TAG]
            missing = desired - {r["value"] for r in ours}
            stale = [r["id"] for r in ours if r["value"] not in desired]
            # Add before deleting so there is no window with no matching rule.
            if missing:
                await self.x.add_rules(
                    [{"value": v, "tag": RULE_TAG} for v in sorted(missing)]
                )
            if stale:
                await self.x.delete_rules(stale)
            self._rules_dirty = False

    # ingest

    def ingest(self, tweet: JSON) -> bool:
        """Record a post from the stream or catch-up.

        Returns True if an alert was queued.
        """
        account = self.store.get_account_by_user_id(tweet.get("author_id", ""))
        if account is None:
            return False
        self.store.advance_cursor(account.handle, tweet["id"])
        reply_to = tweet.get("in_reply_to_user_id")
        is_reply_to_other = bool(reply_to) and reply_to != account.user_id
        if is_reply_to_other and not self.settings.include_replies:
            return False
        text = tweet.get("note_tweet", {}).get("text") or tweet.get("text", "")
        queued = self.store.add_alert(
            tweet_id=tweet["id"],
            handle=account.username,
            kind=kind_of(tweet),
            text=text,
            url=f"https://x.com/{account.username}/status/{tweet['id']}",
            created_at=tweet.get("created_at"),
        )
        if queued:
            self.status["last_post_at"] = now_iso()
            self._deliver.set()
        return queued

    async def catch_up(self, cursors: dict[str, str]) -> None:
        """Fetch what each account posted after its cursor.

        `cursors` is a snapshot taken before the stream connected, so posts the
        live stream delivers meanwhile cannot hide older ones.
        """
        max_age = self.settings.catchup_max_hours * 3600
        floor = int(snowflake_at(time.time() - max_age))
        for account in self.store.list_accounts():
            cursor = cursors.get(account.handle)
            if cursor is None:
                continue
            try:
                since_id = str(max(int(cursor), floor))
                tweets = await self.x.timeline(account.user_id, since_id)
                for tweet in tweets:
                    tweet.setdefault("author_id", account.user_id)
                    self.ingest(tweet)
            except Exception as e:
                log.warning("catch-up for @%s failed: %s", account.username, e)

    # background loops

    async def _run_stream(self, backoff: Backoff) -> None:
        """Hold one stream connection until it ends or fails."""
        self._set_state("connecting")
        await self.sync_rules()
        cursors = {a.handle: a.cursor for a in self.store.list_accounts()}
        connected = False
        async with contextlib.aclosing(self.x.stream()) as events:
            async for event in events:
                if not connected:
                    connected = True
                    backoff.reset()
                    self._set_state("connected")
                    log.info("stream connected")
                    self._catchup = asyncio.create_task(self.catch_up(cursors))
                if event is None:
                    if self._rules_dirty:
                        await self.sync_rules()
                elif "data" in event:
                    self.ingest(event["data"])
                else:
                    log.warning("stream message: %s", event)

    async def _stream_loop(self) -> None:
        backoff = Backoff()
        while True:
            if not self.store.list_accounts():
                self._set_state("idle (no accounts)")
                await asyncio.sleep(2)
                continue
            error: Exception = httpx.ReadError("stream closed by server")
            try:
                await self._run_stream(backoff)
            except Exception as e:  # never let the loop die
                error = e
            delay = backoff.next_delay(error)
            self._set_state(
                "reconnecting" if delay < 5 else "backing off",
                f"{type(error).__name__}: {error}",
            )
            log.warning(
                "stream down (%s), retrying in %.2fs",
                self.status["last_error"],
                delay,
            )
            await asyncio.sleep(delay)

    async def deliver_pending(self) -> None:
        for alert in self.store.pending_alerts():
            await self.notifier.send(format_alert(alert))
            self.store.mark_delivered(alert["tweet_id"])

    async def _delivery_loop(self) -> None:
        while True:
            try:
                await self.deliver_pending()
            except Exception as e:
                log.warning("Discord delivery failed, will retry: %s", e)
            self._deliver.clear()
            # Wake on a new alert, or every 30s to retry failed deliveries.
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._deliver.wait(), timeout=30)
