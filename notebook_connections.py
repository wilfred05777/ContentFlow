"""Local Notebook profile selection and read-only browser connection checks."""
import asyncio
from uuid import uuid4

from playwright.async_api import Error as PlaywrightError
from pydantic import BaseModel, Field
from urllib.parse import urlsplit

from batch_manager import AccountBlocked
from browser_worker import CREATE_NAME, interface_state
from config import NOTEBOOK_HOSTS, NOTEBOOK_URL
from job_store import DEFAULT_NOTEBOOK_PROFILE
from notebook_workflow import NotebookPage, notebook_context, visible_account
from execution_binding import binding, record_check

class ProfileInput(BaseModel):
    name: str = Field(min_length=1, max_length=60)


class AccountSwitch(BaseModel):
    key: str | None = Field(default=None, min_length=1, max_length=80)
    name: str | None = Field(default=None, min_length=1, max_length=60)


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
        self.store.save_settings({"notebook_profile": key, "notebook_disconnected": False, "selection_revision": uuid4().hex})

    def disconnect(self):
        self.ensure_available()
        record_check(self.store, self.selected(), "untested")
        self.store.save_settings({"notebook_disconnected": True})
        self.results.pop(self.selected(), None)

    def status(self):
        key = self.selected()
        result = self.results.get(key, {"state": "untested", "message": "Test this profile to check its Notebook session."})
        info = binding(self.store.settings())
        if key not in self.results or (info["verification_status"] in {"unavailable", "blocked", "capacity", "quota"}
                                       and result["state"] != info["verification_status"]):
            status = info["verification_status"]
            result = dict(state=status, message="Saved account verified. Execution checks the session again."
                          if info["verified"] else f"Profile {status}. Open the dedicated browser and verify the account.")
        if self.store.settings().get("notebook_disconnected"):
            result = dict(state="disconnected", message="Profile disconnected locally. Reconnect to enable execution. Chrome sign-in is retained.")
        if not self.manager.live:
            result = {"state": "unavailable", "message": "Start ContentFlow in live mode to connect Gemini Notebook."}
        saved = self.store.settings().get("notebook_bindings", {})
        return {**info, **result, "selected": key, "busy": self.busy(),
                "profiles": [{"id": ident, "name": label, "email": saved.get(ident, {}).get("account")} for ident, label in self.profiles().items()]}

    def switch_account(self, choice):
        if (choice.key is None) == (choice.name is None):
            raise ValueError("Select a saved Notebook profile or enter a new label.")
        key = choice.key if choice.key is not None else self.rename(choice.name)
        self.select(key)
        self.start()

    def start(self, *, manual=False):
        self.ensure_available()
        settings = self.store.settings()
        key = self.selected()
        if settings.get("notebook_disconnected"):
            raise ValueError("Reconnect the selected profile before opening its browser.")
        if key not in self.profiles():
            raise ValueError("Select a registered Notebook browser profile.")
        record_check(self.store, key, "untested")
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
            if state in {"ready", "homepage", "capacity", "quota", "blocked", "unverified", "untested"}:
                saved = record_check(self.store, key, state, account)
                if saved["state"] == "mismatch":
                    state, message = "mismatch", "Account mismatch. Sign back into the original account or add a separate profile."
                elif saved["state"] == "unverified" and not account:
                    state, message = "unverified", "Account email could not be verified. Check the Google account menu and verify again."
            if state in {"ready", "homepage", "capacity", "quota", "blocked"} and self.results.get(key, {}).get("state") != state:
                with self.store.transaction() as db:
                    db.execute("INSERT INTO profile_checks(profile,state) VALUES (?,?)", (key, state))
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
                            account = await visible_account(page)
                            if not account and state in {"ready", "authenticated_homepage"}:
                                await asyncio.sleep(.3)
                                continue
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
                            if state == "authenticated_homepage" and account:
                                report("homepage", "Authenticated homepage. Create availability is unknown.", account)
                                return
                            if state == "ambiguous":
                                report("unverified", "Ambiguous Notebook controls. Verify the account again.")
                                return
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
