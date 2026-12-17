"""One-shot Notebook operations for paired Chrome workspaces, never arbitrary scripts."""
import asyncio
import os
from contextlib import asynccontextmanager
from pathlib import Path
import secrets
import shutil
from tempfile import TemporaryDirectory
import time

from batch_manager import AccountBlocked, JobBlocked, ControlFailure, CONTROL_ERRORS
from download_manager import existing_result, TRANSFER_TIMEOUT_SECONDS
from notebook_workflow import notebook_url, source_evidence

ADAPTER = "notebook-v3"
ERRORS = {
    "approval": "No current Start Batch click in this dashboard. Reload the Companion and approve again.",
    "mismatch": "Notebook account changed or is not visible. Verify the intended workspace again.",
    "closed": "The assigned Notebook tab closed or changed. Check the job before resuming.",
    "capacity": "Notebook capacity reached. Resolve the limit on this account.",
    "weekly": "Weekly usage limit reached. Generation quota unavailable.",
    "general": "AI usage limit reached. Generation quota unavailable.",
    "quota": "Generation quota reached. Wait for provider availability.",
    "restricted": "Google sign-in or an account restriction requires attention.",
    "control": "The expected Notebook control was unavailable or ambiguous. Inspect the assigned tab.",
    "source": "The exact source could not be verified. Inspect the notebook before retrying.",
    "video": "The video failed or multiple artifacts matched. Review the assigned notebook.",
    "download": "Chrome could not confirm the artifact download. Check Downloads and the Notebook menu.",
    "prompt": "The Short format or exact prompt could not be verified. Review the Notebook dialog.",
}


class Channel:
    def __init__(self):
        self.pending = {}
        self.delivery = asyncio.Queue()
        self.revision = secrets.token_hex(16)
        self.block = None
        self.restrict = None
        self.seen = 0.0

    def invalidate(self, reason):
        self.revision = secrets.token_hex(16)
        for future in self.pending.values():
            if not future.done():
                future.set_exception(AccountBlocked(reason))

    def take(self):
        while not self.delivery.empty():
            command = self.delivery.get_nowait()
            task = self.pending.get(command["id"])
            if task and not task.done():
                return command
        return None

    async def call(self, settings, page, operation, *, record_stages=None, **args):
        if settings["selection_revision"] != self.revision or time.monotonic() - self.seen > 25:
            raise AccountBlocked("Workspace disconnected or changed. Reconnect and verify the account.")
        self.restrict = settings.get("_restrict")
        key = secrets.token_hex(16)
        future = asyncio.get_running_loop().create_future()
        self.pending[key] = future
        timeout = TRANSFER_TIMEOUT_SECONDS + 30 if operation == "download" else settings["navigation_ms"] / 1000 + 20
        self.delivery.put_nowait(dict(id=key, page=page, operation=operation, args=args, trace=True,
                                      email=settings["verified_account"], deadline=int((time.time() + timeout) * 1000)))
        try:
            result = await asyncio.wait_for(future, timeout)
        except TimeoutError:
            raise AccountBlocked("Companion timed out. Check the existing notebook before any retry.") from None
        finally:
            self.pending.pop(key, None)
        if record_stages and result.stages:
            record_stages(*result.stages)
        if result.error:
            if result.error in CONTROL_ERRORS or result.error == "control":
                raise ControlFailure(operation, result.error, result.candidates, result.phase)
            error = AccountBlocked if result.error in {"capacity", "quota", "weekly", "general", "mismatch", "restricted", "closed", "approval"} else JobBlocked
            raise error(ERRORS.get(result.error, ERRORS["control"]))
        if operation == "video" and result.generating:
            return None
        return result.value


def download_root():
    if os.name == "nt":
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders") as key:
            value = winreg.QueryValueEx(key, "{374DE290-123F-4565-9164-39C4925E467B}")[0]
            return Path(os.path.expandvars(value))
    return Path.home() / "Downloads"


def publish_transfer(name, target):
    # Chrome may only stage a server-generated filename under Windows Downloads.
    root = download_root().resolve()
    source = root / "ContentFlow" / name
    if source.resolve() != source or not source.is_file() or existing_result(source) != "video_already_present":
        raise JobBlocked("No validated MP4 in Windows Downloads/ContentFlow. Check Chrome's download directory.")
    with TemporaryDirectory(dir=target.parent) as tmp:
        copy = Path(tmp) / name
        shutil.copyfile(source, copy)
        if existing_result(copy) != "video_already_present" or copy.stat().st_size != source.stat().st_size:
            raise JobBlocked("The staged MP4 failed validation.")
        try:
            if os.name == "nt":
                copy.rename(target)  # Windows never replaces an existing destination.
            else:
                os.link(copy, target)
        except FileExistsError:
            raise JobBlocked("The output filename already exists. Review the saved video.") from None


class CompanionPage:
    optional_notebook_title = True
    record_stages = None

    def __init__(self, settings):
        self.settings = settings
        self.page = secrets.token_hex(16)
        self.url = None

    async def call(self, operation, **args):
        return await self.settings["_channel"].call(self.settings, self.page, operation, record_stages=self.record_stages, url=self.url, **args)

    async def prepare_create(self):
        await self.call("home")

    async def check_account(self, **kwargs):
        await self.call("check")

    async def create(self):
        self.url = notebook_url(await self.call("create"))
        if not self.url:
            raise JobBlocked("Notebook creation is uncertain. Reconcile it manually.")
        return self.url

    async def open(self, url):
        self.url = notebook_url(url)
        if not self.url:
            raise JobBlocked("Invalid Notebook URL.")
        await self.call("open")

    async def prepare_source(self, url):
        self.source = url
        self.route = await self.call("prepareSource", source=url)
        return self.route

    async def submit_source(self):
        await self.call("submitSource", source=self.source, route=self.route)

    async def verify_source(self, url):
        self.source = url
        result = await self.call("verifySource", source=url)
        evidence = source_evidence(result)
        self.source_ids = dict(zip(("selectedSourceId", "registeredSourceId"), evidence or ()))
        return evidence is not None

    async def has_video(self):
        value = await self.call("hasVideo")
        if value not in ("yes", "no"):
            raise JobBlocked("Could not check for existing videos.")
        return value == "yes"

    async def rename(self, prefix):
        await self.call("rename", prefix=prefix)

    async def prepare_short(self, prompt):
        self.prompt = prompt
        self.customization = dict(prompt=prompt, **getattr(self, "source_ids", {}), source=self.source, language=getattr(self, "video_language", None),
                                  later=bool(self.settings.get("generate_later")))
        await self.call("prepareShort", **self.customization)

    async def submit_generation(self):
        await self.call("generateLater" if self.settings.get("generate_later") else "generate", **self.customization)

    async def wait_video(self, generating, gate, *, existing_only=False, expected_title=None):
        limit = self.settings["navigation_ms"]/1000 if existing_only else self.settings["generation_seconds"]
        deadline = time.monotonic() + limit
        while time.monotonic() < deadline:
            start = time.monotonic()
            await gate.wait()
            deadline += time.monotonic() - start
            title = await self.call("video", title=expected_title)
            if title:
                return title
            if title is None:
                generating()
            await asyncio.sleep(2)
        return None

    async def download(self, title, target):
        name = secrets.token_hex(24) + ".mp4"
        if await self.call("download", title=title, name=name) != name:
            raise JobBlocked("Chrome did not confirm the expected MP4.")
        await asyncio.to_thread(publish_transfer, name, target)


class CompanionBrowser:
    def __init__(self, settings):
        self.settings = settings

    @asynccontextmanager
    async def job_page(self):
        yield CompanionPage(self.settings)


@asynccontextmanager
async def companion_session(settings):
    if not settings.get("_channel") or not settings.get("verified_account"):
        raise AccountBlocked("Verify this Chrome workspace before execution.")
    yield CompanionBrowser(settings)
