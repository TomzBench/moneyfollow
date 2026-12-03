"""FastAPI app: account management API, status, and the single-page UI."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, cast

from fastapi import FastAPI, HTTPException, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel

from .config import Settings
from .db import Store
from .discord import DiscordNotifier
from .service import AccountExists, InvalidHandle, Watcher
from .xapi import XClient, XError, XUserNotFound

INDEX_HTML = Path(__file__).parent / "static" / "index.html"


class NewAccount(BaseModel):
    handle: str


def create_app(watcher: Watcher | None = None) -> FastAPI:
    """Build the app.

    Pass a ready Watcher (tests) to skip settings and background tasks.
    """

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        if watcher is not None:
            app.state.watcher = watcher
            yield
            return
        settings = Settings.from_env()
        store = Store(settings.db_path)
        x = XClient(settings.x_bearer_token)
        notifier = DiscordNotifier(
            settings.discord_webhook_url, settings.discord_mention
        )
        app.state.watcher = Watcher(store, x, notifier, settings)
        app.state.watcher.start()
        try:
            yield
        finally:
            await app.state.watcher.stop()
            await x.aclose()
            await notifier.aclose()
            store.close()

    app = FastAPI(title="moneyfollow", lifespan=lifespan)

    def w() -> Watcher:
        return cast("Watcher", app.state.watcher)

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(INDEX_HTML)

    @app.get("/api/status")
    def status() -> dict[str, str | None]:
        return w().status

    @app.get("/api/accounts")
    def list_accounts() -> list[dict[str, str]]:
        return [a.as_dict() for a in w().store.list_accounts()]

    @app.post("/api/accounts", status_code=201)
    async def add_account(body: NewAccount) -> dict[str, str]:
        try:
            return (await w().add_account(body.handle)).as_dict()
        except InvalidHandle:
            raise HTTPException(
                422,
                "Not a valid X handle (letters, digits, underscore; max 15)",
            ) from None
        except AccountExists:
            raise HTTPException(409, "Already following that account") from None
        except XUserNotFound:
            raise HTTPException(404, "No X account with that handle") from None
        except XError as e:
            raise HTTPException(502, str(e)) from e

    @app.delete("/api/accounts/{handle}", status_code=204)
    async def remove_account(handle: str) -> Response:
        if not await w().remove_account(handle):
            raise HTTPException(404, "Not following that account")
        return Response(status_code=204)

    @app.get("/api/alerts")
    def recent_alerts(limit: int = 50) -> list[dict[str, Any]]:
        return w().store.recent_alerts(max(1, min(limit, 500)))

    @app.post("/api/test-alert", status_code=204)
    async def test_alert() -> Response:
        accounts = w().store.list_accounts()
        handles = ", ".join(f"@{a.username}" for a in accounts)
        message = f"moneyfollow test: following {handles or 'no accounts yet'}"
        try:
            await w().notifier.send(message)
        except Exception as e:
            raise HTTPException(
                502, f"Discord rejected the test message: {e}"
            ) from e
        return Response(status_code=204)

    return app
