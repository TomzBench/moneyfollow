import asyncio
import time

import pytest

from moneyfollow.service import (
    RULE_MAX_LEN,
    RULE_TAG,
    AccountExists,
    Backoff,
    InvalidHandle,
    Watcher,
    build_rules,
    snowflake_at,
)
from moneyfollow.xapi import XError, XUserNotFound
from tests.conftest import FakeNotifier, FakeX

run = asyncio.run


def new_id(offset: float = 0) -> str:
    """A post id created `offset` seconds from now."""
    return str(int(snowflake_at(time.time() + offset)) + 1)


def test_build_rules_packs_and_splits() -> None:
    assert build_rules([]) == []
    assert build_rules(["cloudflare", "eastdakota"]) == [
        "from:cloudflare OR from:eastdakota"
    ]
    names = [f"user_{i:010d}" for i in range(200)]
    rules = build_rules(names)
    assert len(rules) > 1
    assert all(len(r) <= RULE_MAX_LEN for r in rules)
    assert sum(r.count("from:") for r in rules) == 200


def test_snowflake_matches_known_post_time() -> None:
    # Post 1212092628029698048 was created during 2019-12-31T19:26:16Z.
    known = 1212092628029698048
    assert (
        int(snowflake_at(1577820376)) <= known < int(snowflake_at(1577820377))
    )


def test_backoff_follows_failure_type() -> None:
    backoff = Backoff()
    rate_limited = XError(429, "")
    assert [backoff.next_delay(rate_limited) for _ in range(2)] == [60, 120]
    assert [backoff.next_delay(XError(503, "")) for _ in range(2)] == [5, 10]
    assert backoff.next_delay(TimeoutError()) == 20
    backoff.reset()
    assert backoff.next_delay(XError(503, "")) == 5


def test_add_and_remove_sync_rules(watcher: Watcher, x: FakeX) -> None:
    run(watcher.add_account("@EastDakota"))
    run(watcher.add_account("cloudflare"))
    assert [r["value"] for r in x.rules] == [
        "from:cloudflare OR from:eastdakota"
    ]
    assert x.rules[0]["tag"] == RULE_TAG

    assert run(watcher.remove_account("eastdakota")) is True
    assert [r["value"] for r in x.rules] == ["from:cloudflare"]
    assert run(watcher.remove_account("eastdakota")) is False


def test_sync_leaves_foreign_rules_alone(watcher: Watcher, x: FakeX) -> None:
    foreign = {"id": "99", "value": "cats", "tag": "someone-else"}
    x.rules.append(foreign)
    run(watcher.add_account("cloudflare"))
    run(watcher.remove_account("cloudflare"))
    assert x.rules == [foreign]


def test_add_account_rejections(watcher: Watcher) -> None:
    with pytest.raises(InvalidHandle):
        run(watcher.add_account("not a handle"))
    with pytest.raises(XUserNotFound):
        run(watcher.add_account("nobody"))
    run(watcher.add_account("cloudflare"))
    with pytest.raises(AccountExists):
        run(watcher.add_account("CloudFlare"))


def test_add_account_rolls_back_when_rule_sync_fails(
    watcher: Watcher, x: FakeX
) -> None:
    x.fail_rules = True
    with pytest.raises(RuntimeError):
        run(watcher.add_account("cloudflare"))
    assert watcher.store.list_accounts() == []


def test_ingest_dedupes_filters_replies_and_advances_cursor(
    watcher: Watcher,
) -> None:
    run(watcher.add_account("cloudflare"))
    post, reply, thread = new_id(1), new_id(2), new_id(3)
    mine = {"author_id": "222"}

    assert watcher.ingest({"id": post, "text": "hello", **mine}) is True
    assert watcher.ingest({"id": post, "text": "hello", **mine}) is False
    to_other = {"id": reply, "text": "@x hi", "in_reply_to_user_id": "5"}
    assert watcher.ingest({**to_other, **mine}) is False
    to_self = {"id": thread, "text": "2/2", "in_reply_to_user_id": "222"}
    assert watcher.ingest({**to_self, **mine}) is True
    untracked = {"id": new_id(4), "author_id": "999", "text": "untracked"}
    assert watcher.ingest(untracked) is False

    pending = [a["tweet_id"] for a in watcher.store.pending_alerts()]
    assert pending == [post, thread]
    account = watcher.store.get_account("cloudflare")
    assert account is not None
    assert account.cursor == thread


def test_catch_up_uses_snapshot_cursor(watcher: Watcher, x: FakeX) -> None:
    account = run(watcher.add_account("cloudflare"))
    snapshot = {"cloudflare": account.cursor}
    missed, live = new_id(1), new_id(2)
    x.timelines["222"] = [
        {"id": missed, "text": "missed"},
        {"id": live, "text": "live"},
    ]

    # The stream delivers the newer post first; catch-up must still find
    # the older one.
    watcher.ingest({"id": live, "author_id": "222", "text": "live"})
    run(watcher.catch_up(snapshot))

    pending = [a["tweet_id"] for a in watcher.store.pending_alerts()]
    assert pending == [missed, live]


def test_catch_up_is_bounded_by_max_age(watcher: Watcher, x: FakeX) -> None:
    run(watcher.add_account("cloudflare"))
    run(watcher.catch_up({"cloudflare": "1"}))
    ((_, since_id),) = x.timeline_calls
    max_age = watcher.settings.catchup_max_hours * 3600
    floor = int(snowflake_at(time.time() - max_age - 5))
    assert int(since_id) >= floor


def test_delivery_retries_after_failure(
    watcher: Watcher, notifier: FakeNotifier
) -> None:
    run(watcher.add_account("cloudflare"))
    post = new_id(1)
    watcher.ingest(
        {
            "id": post,
            "author_id": "222",
            "text": "line one\nline two",
            "referenced_tweets": [{"type": "quoted", "id": "1"}],
        }
    )

    notifier.fail = True
    with pytest.raises(RuntimeError):
        run(watcher.deliver_pending())
    assert len(watcher.store.pending_alerts()) == 1

    notifier.fail = False
    run(watcher.deliver_pending())
    assert watcher.store.pending_alerts() == []
    url = f"https://x.com/cloudflare/status/{post}"
    assert notifier.sent == [
        f"**@cloudflare** quoted\n> line one\n> line two\n{url}"
    ]
