"""Short-lived Companion sessions. No browser credentials or SQLite writes."""
import logging
import re
import secrets
import time
from datetime import UTC, datetime
from contextvars import ContextVar
from typing import Literal

from fastapi import HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from companion_execution import ADAPTER, Channel

APP_VERSION = "0.4.4"
LOGGER = logging.getLogger("contentflow.companion")
EXTENSION_ORIGIN = "chrome-extension://hhdgaahdkodkmcldgdbimhdejicmdmff"
REPORT = "/api/companion/report"
READ_ONLY = "Verify this workspace and preview the intended records again. Use Quick Start for workspace jobs."
workspace = ContextVar("workspace", default=None)


class Reply(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=r"^[a-f0-9]{32}$")
    value: str = Field(default="", max_length=2048)
    error: str = Field(default="", max_length=32)
    limit: str = Field(default="", max_length=180)
    generating: bool = False
    stages: list[Literal["web_search_submitted", "source_title_found", "source_title_clicked",
                         "source_guide_opened", "video_overview_found", "video_overview_clicked",
                         "customization_opened", "short_selected", "custom_topic_found",
                         "prompt_inserted", "prompt_verified", "generate_now_available",
                         "generate_later_available"]] = Field(default_factory=list, max_length=16)
    candidates: int = Field(default=0, ge=0, le=100000)
    phase: Literal["locating","preparing","website","submitting","searching","importing","verifying","customizing","format","topic","generation"] = "locating"


class Observation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    session: str = Field(pattern=r"^[a-f0-9]{64}$")
    instance: str = Field(pattern=r"^[a-f0-9]{32}$")
    adapter: str = Field(default="", max_length=32)
    extension_version: str = Field(default="", pattern=r"^(?:[0-9]{1,5}(?:\.[0-9]{1,5}){0,3})?$")
    reply: Reply | None = None
    email: str = Field(default="", max_length=254)
    notebook: str = Field(default="", max_length=254)
    state: Literal["idle", "checking", "sign_in", "homepage", "unknown", "closed", "restricted", "capacity", "quota"]


def identity(value):
    return value.casefold() if re.fullmatch(r"[^\s@<>]+@[^\s@<>]+\.[^\s@<>]+", value) else ""


def install_companion(app, live):
    sessions = {}

    def lookup(key):
        now = time.monotonic()
        for old in [k for k, v in sessions.items() if now - v["seen"] > 600]:
            LOGGER.info("Companion session expired after inactivity")
            del sessions[old]
        return sessions.get(key)

    @app.post("/api/companion/session")
    async def session():
        if not live:
            raise HTTPException(403, "Open the live dashboard to pair Chrome.")
        lookup(None)
        if len(sessions) >= 256:
            raise HTTPException(429, "Too many browser sessions. Close unused dashboards and wait.")
        key = secrets.token_hex(32)
        sessions[key] = dict(seen=time.monotonic(), token=None, channel=Channel())
        return {"session": key}

    @app.post(REPORT)
    async def report(request: Request, data: Observation):
        entry = lookup(data.session)
        if not entry or request.headers.get("origin") != EXTENSION_ORIGIN:
            raise HTTPException(403, "Reconnect this dashboard.")
        if entry["token"]:
            if entry["instance"] != data.instance or not secrets.compare_digest(
                    request.headers.get("authorization", ""), "Bearer " + entry["token"]):
                LOGGER.warning("Companion report rejected due to token or instance mismatch")
                raise HTTPException(403, "This browser connection belongs to another session.")
        else:
            entry.update(token=secrets.token_urlsafe(32), instance=data.instance)
        email, actual = identity(data.email), identity(data.notebook)
        state = data.state
        if state == "homepage":
            state = ("identity_unavailable" if not email else "unknown" if not actual else
                     "verified" if email == actual else "mismatch")
        channel = entry["channel"]
        now = time.monotonic()
        available = data.adapter == ADAPTER
        previous = (entry.get("state"), entry.get("email"), entry.get("notebook"), entry.get("adapter"))
        if previous != (state, email, actual, available) or now - entry["seen"] > 25:
            LOGGER.info("Companion binding changed state=%s compatible=%s heartbeat_late=%s",
                        state, available, now - entry["seen"] > 25)
            channel.invalidate("Workspace changed or disconnected. Verify this account again.")
        channel.seen = now
        entry.update(seen=now, email=email, notebook=actual, state=state, adapter=available,
                     reported_adapter=data.adapter, extension_version=data.extension_version,
                     heartbeat=datetime.now(UTC).isoformat())
        if data.reply:
            task = channel.pending.get(data.reply.id)
            if task and not task.done():
                if data.reply.limit:
                    from availability import restriction
                    info = restriction(data.reply.limit)
                    if info and channel.restrict:
                        channel.restrict(data.reply.limit)
                task.set_result(data.reply)
                if data.reply.error in {"capacity", "restricted", "mismatch", "closed"}:
                    channel.block = data.reply.error
                    channel.invalidate("The Notebook session requires attention. Reconnect and verify.")
        ready = state == "verified" and available and not channel.block
        manager = app.state.manager
        active = manager.task and not manager.task.done() and manager.owner == data.session
        return {"token": entry["token"], "active": bool(active), "batch": manager.batch_id if active else None,
                "command": channel.take() if ready and active and manager.gate.is_set() and (not manager.account_block or "quota" in manager.account_block.lower()) else None}

    @app.post("/api/companion/status")
    async def status(request: Request):
        key = request.headers.get("x-workspace")
        entry = lookup(key)
        if not entry:
            raise HTTPException(410, "Reconnect this dashboard.")
        result = dict(backend_version=APP_VERSION, expected_adapter=ADAPTER,
                      reported_adapter=entry.get("reported_adapter", ""),
                      extension_version=entry.get("extension_version", ""),
                      heartbeat=entry.get("heartbeat"), paired=bool(entry["token"]))
        if not entry["token"] or time.monotonic() - entry["seen"] > 25:
            return dict(result, state="disconnected", verified=False, identity_verified=False)
        result.update({k: entry[k] for k in ("state", "email", "notebook")})
        result.update(preview_binding(key), identity_verified=entry["state"] == "verified",
                      controls=app.state.manager.owner == key)
        if entry["channel"].block:
            result["state"] = entry["channel"].block
        if entry["adapter"]:
            result["adapter"] = ADAPTER
        return result

    def preview_binding(key):
        entry = lookup(key)
        current = entry and entry["token"] and time.monotonic() - entry["seen"] <= 25
        state = (entry["channel"].block or entry["state"]) if current else "disconnected"
        verified = bool(current and entry["adapter"] and state == "verified")
        return dict(browser_mode="companion", connection_id=entry["instance"] if current else None,
                    verification_status=state, verified_account=entry["notebook"] if state == "verified" else None,
                    selection_revision=entry["channel"].revision if current else None,
                    verified=verified, notebook_profile="workspace-" + entry["instance"] if verified else None)

    def require(key, snapshot=None, *, preview=True):
        current = preview_binding(key)
        if not current["verified"]:
            raise HTTPException(403, "Workspace unavailable. Reload the Companion, verify both emails and check service limits.")
        if snapshot is not None:
            fields = ["browser_mode", "connection_id", "notebook_profile", "verified_account", "verified"]
            if preview:
                fields.append("selection_revision")
            if any(snapshot.get(k) != current[k] for k in fields):
                raise HTTPException(403, "Workspace or account changed. Verify and preview the selected records again.")
        return current, sessions[key]["channel"]

    def change_project(key):
        entry = lookup(key)
        manager = app.state.manager
        if entry and not (manager.owner == key and manager.task and not manager.task.done()):
            entry["channel"].invalidate("Project changed. Preview the selected records again.")

    app.state.change_workspace_project = change_project
    app.state.require_workspace = require
    return preview_binding
