"""Thin async client for the parts of the X API v2 this service uses."""

import json
from collections.abc import AsyncGenerator
from typing import Any

import httpx

BASE_URL = "https://api.x.com/2"
RULES_PATH = "/tweets/search/stream/rules"
TWEET_FIELDS = (
    "created_at,author_id,referenced_tweets,in_reply_to_user_id,note_tweet"
)

JSON = dict[str, Any]


class XError(Exception):
    def __init__(self, status: int, body: str):
        super().__init__(f"X API HTTP {status}: {body[:300]}")
        self.status = status
        self.body = body


class XUserNotFound(Exception):
    pass


class XClient:
    def __init__(self, bearer_token: str):
        self._http = httpx.AsyncClient(
            base_url=BASE_URL,
            headers={
                "Authorization": f"Bearer {bearer_token}",
                "User-Agent": "moneyfollow/0.1",
            },
            timeout=30,
        )

    async def aclose(self) -> None:
        await self._http.aclose()

    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: JSON | None = None,
        body: JSON | None = None,
    ) -> JSON:
        resp = await self._http.request(method, path, params=params, json=body)
        if resp.status_code >= 400:
            raise XError(resp.status_code, resp.text)
        data: JSON = resp.json()
        return data

    async def get_user(self, username: str) -> JSON:
        """Return {"id", "username"} for a handle."""
        try:
            body = await self._request("GET", f"/users/by/username/{username}")
        except XError as e:
            if e.status in (400, 404):
                raise XUserNotFound(username) from e
            raise
        if "data" not in body:
            raise XUserNotFound(username)
        user: JSON = body["data"]
        return user

    async def timeline(self, user_id: str, since_id: str) -> list[JSON]:
        """Posts by user_id newer than since_id, oldest first."""
        params: JSON = {
            "max_results": 100,
            "since_id": since_id,
            "tweet.fields": TWEET_FIELDS,
        }
        tweets: list[JSON] = []
        while True:
            page = await self._request(
                "GET", f"/users/{user_id}/tweets", params=params
            )
            tweets += page.get("data", [])
            next_token = page.get("meta", {}).get("next_token")
            if not next_token:
                break
            params["pagination_token"] = next_token
        return sorted(tweets, key=lambda t: int(t["id"]))

    async def list_rules(self) -> list[JSON]:
        body = await self._request("GET", RULES_PATH)
        rules: list[JSON] = body.get("data", [])
        return rules

    async def add_rules(self, rules: list[JSON]) -> None:
        body = await self._request("POST", RULES_PATH, body={"add": rules})
        if body.get("errors"):
            raise XError(200, json.dumps(body["errors"]))

    async def delete_rules(self, ids: list[str]) -> None:
        await self._request("POST", RULES_PATH, body={"delete": {"ids": ids}})

    async def stream(self) -> AsyncGenerator[JSON | None, None]:
        """Connect to the filtered stream.

        Yields None once connected and for every keep-alive, and the parsed
        payload for every delivered post. X sends a keep-alive every 20s, so a
        read timeout means the connection is dead.
        """
        params = {
            "tweet.fields": TWEET_FIELDS,
            "expansions": "author_id",
            "user.fields": "username",
        }
        timeout = httpx.Timeout(30, read=35)
        async with self._http.stream(
            "GET", "/tweets/search/stream", params=params, timeout=timeout
        ) as resp:
            if resp.status_code != 200:
                raise XError(
                    resp.status_code,
                    (await resp.aread()).decode(errors="replace"),
                )
            yield None
            async for raw in resp.aiter_lines():
                line = raw.strip()
                yield json.loads(line) if line else None
