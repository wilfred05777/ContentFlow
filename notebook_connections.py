"""Local Notebook profile selection and read-only browser connection checks."""
import asyncio
import re
from uuid import uuid4

from playwright.async_api import Error as PlaywrightError
from pydantic import BaseModel, Field
from urllib.parse import urlsplit

from batch_manager import AccountBlocked
from browser_worker import CREATE_NAME, interface_state
from config import NOTEBOOK_HOSTS, NOTEBOOK_URL
from job_store import DEFAULT_NOTEBOOK_PROFILE
from notebook_workflow import NotebookPage, notebook_context

ACCOUNT_NAME = re.compile(r"^Google Account(?:\s|:)", re.I)
EMAIL_ADDRESS = re.compile(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


class ProfileInput(BaseModel):
    name: str = Field(min_length=1, max_length=60)


class NotebookConnections:
    def __init__(self, store, manager, *, context=notebook_context):
        self.store, self.manager, self.context = store, manager, context
        self.task = None
        self.results = {}

    def profiles(self):
        settings = self.store.settings()
        return {DEFAULT_NOTEBOOK_PROFILE: "Original Notebook profile"} | settings.get("notebook_profiles", {})

    def selected(self):
        return self.store.settings().get("notebook_profile", DEFAULT_NOTEBOOK_PROFILE)

    def busy(self):
        return self.task is not None and not self.task.done()

    def ensure_closed(self):
        if self.busy():
            raise ValueError("Close the Notebook connection window before starting a batch or switching profiles.")

    def ensure_available(self):
        if not self.manager.live:
            raise ValueError("Start ContentFlow with --live to connect Gemini Notebook.")
        self.manager.ensure_idle()
        self.ensure_closed()

    def rename(self, name, key=None):
        self.ensure_available()
        profiles = self.profiles()
        name = name.strip()
        if not name or any(not char.isprintable() for char in name):
            raise ValueError("Enter a readable profile label.")
        if key is not None and key not in profiles:
            raise ValueError("Select a registered Notebook browser profile.")
        if any(label.casefold() == name.casefold() for ident, label in profiles.items() if ident != key):
            raise ValueError("Choose a different profile label.")
        key = key or "notebook-" + uuid4().hex
        self.store.save_settings({"notebook_profiles": profiles | {key: name}})
        return key

    def select(self, key):
        self.ensure_available()
        if key not in self.profiles():
            raise ValueError("Select a registered Notebook browser profile.")
        self.store.save_settings({"notebook_profile": key})

    def status(self):
        key = self.selected()
        result = self.results.get(key, {"state": "untested", "message": "Test this profile to check its Notebook session."})
        if not self.manager.live:
            result = {"state": "unavailable", "message": "Start ContentFlow in live mode to connect Gemini Notebook."}
        return {**result, "selected": key, "busy": self.busy(),
                "profiles": [{"id": ident, "name": label} for ident, label in self.profiles().items()]}

    def start(self, *, manual=False):
        self.ensure_available()
        settings = self.store.settings()
        key = self.selected()
        settings["notebook_profile"] = key
        self.results[key] = {"state": "checking", "message": "Opening the selected Chrome profile."}
        self.task = asyncio.create_task(self.check(key, settings, manual))

    async def stop(self):
        if self.busy():
            key = self.selected()
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
            self.results[key] = {"state": "untested", "message": "Notebook browser closed. Test again when ready."}

    async def check(self, key, settings, manual):
        loop = asyncio.get_running_loop()

        def report(state, message, account=None):
            self.results[key] = dict(state=state, message=message, account=account)

        try:
            async with self.context(settings) as browser:
                page = browser.pages[0] if browser.pages else await browser.new_page()
                notebook = NotebookPage(page, settings)
                await notebook.navigate(NOTEBOOK_URL)
                deadline = loop.time() + settings["sign_in_seconds"]
                if manual:
                    report("manual", "Use the Google account menu in Chrome to sign in or out, then close the window and test again.")
                    while not page.is_closed() and loop.time() < deadline:
                        await asyncio.sleep(.5)
                    report("untested", "Test this profile to check the current Notebook session.")
                    return
                last = "unknown"
                while not page.is_closed() and loop.time() < deadline:
                    try:
                        state = await asyncio.wait_for(interface_state(page), deadline - loop.time())
                    except TimeoutError:
                        break
                    except PlaywrightError:
                        if page.is_closed():
                            break
                        await asyncio.sleep(.5)
                        continue
                    if state == "sign_in":
                        report("sign_in_required", "Complete Google sign-in or MFA in the dedicated Chrome window.")
                    elif urlsplit(page.url).path in {"", "/"}:
                        if state in {"ready", "authenticated_homepage", "ambiguous",
                                     "NOTEBOOK_LIMIT_REACHED", "VIDEO_QUOTA_REACHED"}:
                            await notebook.check_account()
                            account_control = page.get_by_role("button", name=ACCOUNT_NAME).or_(
                                page.get_by_role("link", name=ACCOUNT_NAME)
                            ).filter(visible=True)
                            account = None
                            if await account_control.count() == 1:
                                label = (await account_control.get_attribute("aria-label")
                                         or await account_control.get_attribute("title") or "")
                                matches = EMAIL_ADDRESS.findall(label)
                                if len(matches) == 1:
                                    account = matches[0]
                            if state == "NOTEBOOK_LIMIT_REACHED":
                                report("capacity", "Notebook capacity reached for this account. Review capacity in Gemini Notebook.", account)
                                return
                            if state == "VIDEO_QUOTA_REACHED":
                                report("quota", "Video generation quota reached. Wait for availability.", account)
                                return
                            if state == "ready":
                                create = page.get_by_role("button", name=CREATE_NAME).or_(
                                    page.get_by_role("link", name=CREATE_NAME)
                                ).filter(visible=True)
                                if await create.count() == 1 and await create.is_enabled():
                                    report("ready", "Notebook homepage ready. Create is available; capacity was not exercised.", account)
                                    return
                            report("homepage", "Authenticated homepage found. Create availability could not be verified.", account)
                        elif urlsplit(page.url).hostname in NOTEBOOK_HOSTS:
                            await notebook.check_account()
                    if state != "unknown":
                        last = state
                    await asyncio.sleep(min(.5, max(0, deadline - loop.time())))
                if page.is_closed():
                    report("untested", "Chrome was closed. Test again when ready.")
                elif last == "sign_in":
                    report("sign_in_required", "Sign-in did not finish. Test again and complete Google sign-in or MFA.")
                elif self.results[key]["state"] != "homepage":
                    report("unverified", "Notebook homepage could not be verified in this profile.")
        except AccountBlocked as error:
            report("blocked", str(error))
        except asyncio.CancelledError:
            report("untested", "Notebook connection check cancelled.")
            raise
        except Exception:
            report("unverified", "Chrome could not verify this connection. Close other windows using this profile and try again.")
