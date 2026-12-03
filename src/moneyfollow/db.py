"""SQLite persistence: followed accounts and the alert outbox."""

import sqlite3
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts (
    handle   TEXT PRIMARY KEY,   -- lowercased username
    username TEXT NOT NULL,      -- username as X spells it
    user_id  TEXT NOT NULL UNIQUE,
    cursor   TEXT NOT NULL,      -- newest post id seen; catch-up starts here
    added_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS alerts (
    tweet_id     TEXT PRIMARY KEY,
    handle       TEXT NOT NULL,
    kind         TEXT NOT NULL,
    text         TEXT NOT NULL,
    url          TEXT NOT NULL,
    created_at   TEXT,
    delivered_at TEXT            -- NULL until Discord accepted it
);
"""

Alert = dict[str, Any]


def now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


@dataclass(frozen=True)
class Account:
    handle: str
    username: str
    user_id: str
    cursor: str
    added_at: str

    def as_dict(self) -> dict[str, str]:
        return asdict(self)


class Store:
    def __init__(self, path: str):
        self.db = sqlite3.connect(
            path, check_same_thread=False, isolation_level=None
        )
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(SCHEMA)

    def close(self) -> None:
        self.db.close()

    # accounts

    def list_accounts(self) -> list[Account]:
        rows = self.db.execute("SELECT * FROM accounts ORDER BY handle")
        return [Account(**dict(r)) for r in rows]

    def get_account(self, handle: str) -> Account | None:
        row = self.db.execute(
            "SELECT * FROM accounts WHERE handle = ?", (handle.lower(),)
        ).fetchone()
        return Account(**dict(row)) if row else None

    def get_account_by_user_id(self, user_id: str) -> Account | None:
        row = self.db.execute(
            "SELECT * FROM accounts WHERE user_id = ?", (user_id,)
        ).fetchone()
        return Account(**dict(row)) if row else None

    def add_account(self, username: str, user_id: str, cursor: str) -> Account:
        account = Account(
            handle=username.lower(),
            username=username,
            user_id=user_id,
            cursor=cursor,
            added_at=now_iso(),
        )
        self.db.execute(
            "INSERT INTO accounts (handle, username, user_id, cursor, added_at)"
            " VALUES (:handle, :username, :user_id, :cursor, :added_at)",
            account.as_dict(),
        )
        return account

    def remove_account(self, handle: str) -> bool:
        cur = self.db.execute(
            "DELETE FROM accounts WHERE handle = ?", (handle.lower(),)
        )
        return cur.rowcount > 0

    def advance_cursor(self, handle: str, tweet_id: str) -> None:
        self.db.execute(
            "UPDATE accounts SET cursor = ?"
            " WHERE handle = ? AND CAST(cursor AS INTEGER) < ?",
            (tweet_id, handle, int(tweet_id)),
        )

    # alerts

    def add_alert(
        self,
        *,
        tweet_id: str,
        handle: str,
        kind: str,
        text: str,
        url: str,
        created_at: str | None,
    ) -> bool:
        """Queue an alert. Returns False if this post was already queued."""
        cur = self.db.execute(
            "INSERT OR IGNORE INTO alerts"
            " (tweet_id, handle, kind, text, url, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (tweet_id, handle, kind, text, url, created_at),
        )
        return cur.rowcount > 0

    def pending_alerts(self) -> list[Alert]:
        rows = self.db.execute(
            "SELECT * FROM alerts WHERE delivered_at IS NULL"
            " ORDER BY CAST(tweet_id AS INTEGER)"
        )
        return [dict(r) for r in rows]

    def mark_delivered(self, tweet_id: str) -> None:
        self.db.execute(
            "UPDATE alerts SET delivered_at = ? WHERE tweet_id = ?",
            (now_iso(), tweet_id),
        )

    def recent_alerts(self, limit: int = 50) -> list[Alert]:
        rows = self.db.execute(
            "SELECT * FROM alerts"
            " ORDER BY CAST(tweet_id AS INTEGER) DESC LIMIT ?",
            (limit,),
        )
        return [dict(r) for r in rows]
