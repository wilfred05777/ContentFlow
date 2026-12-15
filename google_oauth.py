"""Google desktop OAuth for the live dashboard. Secrets are encrypted with Windows DPAPI."""
import base64
import ctypes
import hashlib
import json
import os
import re
import secrets
import threading
import time
import webbrowser
from ctypes import wintypes
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

READ = "https://www.googleapis.com/auth/spreadsheets.readonly"
WRITE = "https://www.googleapis.com/auth/spreadsheets"
EMAIL = "https://www.googleapis.com/auth/userinfo.email"
TOKEN_URL = "https://oauth2.googleapis.com/token"


def desktop_client(document):
    client = document.get("installed") if isinstance(document, dict) else None
    if not isinstance(client, dict):
        raise ValueError("Upload the JSON for a Google OAuth Desktop app client.")
    identifier, secret = client.get("client_id"), client.get("client_secret")
    if not isinstance(identifier, str) or not re.fullmatch(r"[A-Za-z0-9-]{1,150}\.apps\.googleusercontent\.com", identifier):
        raise ValueError("The desktop client ID is missing or invalid.")
    if not isinstance(secret, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,256}", secret):
        raise ValueError("The desktop client secret is missing or invalid.")
    return {"client_id": identifier, "client_secret": secret}


def dpapi(data, *, decrypt=False):
    if os.name != "nt":
        raise ValueError("Secure Google credential storage requires Windows.")
    class Blob(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("data", ctypes.c_void_p)]

    buffer = ctypes.create_string_buffer(data)
    source, output = Blob(len(data), ctypes.addressof(buffer)), Blob()
    crypt = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    release = kernel.LocalFree
    release.argtypes = [ctypes.c_void_p]
    release.restype = ctypes.c_void_p
    call = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    call.argtypes = [ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                     ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(Blob)]
    call.restype = wintypes.BOOL
    if not call(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(output)):
        raise ValueError("Windows could not access the encrypted Google credentials for this Windows account.")
    try:
        return ctypes.string_at(output.data, output.size)
    finally:
        release(output.data)


def google_request(url, *, data=None, token=None):
    headers = {"Authorization": "Bearer " + token} if token else {}
    request = Request(url, data=urlencode(data).encode() if data is not None else None, headers=headers)
    try:
        with urlopen(request, timeout=15) as response:
            payload = response.read(65537)
        if len(payload) > 65536:
            raise ValueError("Google returned an oversized OAuth response.")
        return json.loads(payload) if payload.strip() else {}
    except HTTPError as error:
        try:
            reason = json.loads(error.read(8192)).get("error")
        except (ValueError, OSError):
            reason = None
        if reason == "invalid_grant":
            raise ExpiredConnection("Google authorization expired or was revoked. Reconnect your account.") from None
        if reason == "invalid_client":
            raise ValueError("Google rejected the desktop client. Check the OAuth client configuration.") from None
        raise ValueError(f"Google OAuth returned HTTP {error.code}. Try reconnecting.") from None
    except (URLError, TimeoutError):
        raise ValueError("Could not reach Google OAuth. Check the network and try again.") from None


class ExpiredConnection(ValueError):
    pass


class GoogleConnection:
    def __init__(self, path, live, *, protect=dpapi, request=google_request, open_browser=webbrowser.open):
        self.path, self.live = path, live
        self.protect, self.request, self.open_browser = protect, request, open_browser
        self.lock = threading.RLock()
        self.pending = None
        self.exchanging = False
        self.last_error = ""

    def require_live(self):
        if not self.live:
            raise ValueError("Google Sheets is unavailable in demo mode. Start ContentFlow with --live.")

    def authorization_in_progress(self):
        pending = self.pending
        return self.exchanging or bool(pending and pending["deadline"] > time.monotonic())

    def load(self):
        if not self.path.exists():
            return {}
        try:
            config = json.loads(self.protect(self.path.read_bytes(), decrypt=True))
            if not isinstance(config, dict):
                raise ValueError("Invalid credential configuration.")
            return config
        except (OSError, ValueError):
            raise ValueError("Google credentials could not be read. Use the Windows account that configured them.") from None

    def save(self, data):
        encrypted = self.protect(json.dumps(data).encode())
        tmp = self.path.with_name(self.path.name + "." + secrets.token_hex(8) + ".tmp")
        try:
            with tmp.open("xb") as file:
                file.write(encrypted)
            tmp.replace(self.path)
        except OSError:
            raise ValueError("Windows could not save encrypted Google credentials.") from None
        finally:
            tmp.unlink(missing_ok=True)

    def configure(self, document):
        self.require_live()
        client = desktop_client(document)
        with self.lock:
            previous = self.load()
            if previous.get("token") and previous.get("client") != client:
                raise ValueError("Disconnect the current Google account before replacing its desktop client.")
            self.save(previous | {"client": client})
            self.pending = None
            self.last_error = ""

    def status(self):
        if not self.live:
            return {"state": "unavailable", "message": "Start ContentFlow with --live to connect to Google Sheets."}
        with self.lock:
            try:
                config = self.load()
            except ValueError as error:
                return {"state": "configuration_error", "message": str(error)}
            token = config.get("token", {})
            if self.pending and self.pending["deadline"] <= time.monotonic():
                self.pending = None
                self.last_error = "Google sign-in timed out. Select Reconnect to try again."
            expired = token.get("expires_at", 0) <= time.time()
            current = ("authorizing" if self.pending else "expired" if token.get("revoked") else
                       "refresh_required" if token and expired else "connected" if token else
                       "authorization_required" if "client" in config else "not_configured")
            scopes = token.get("scopes", [])
            return dict(state=current, configured="client" in config, account=token.get("email"),
                        can_disconnect=bool(token or self.pending), read=READ in scopes or WRITE in scopes,
                        write_scope=WRITE in scopes, write_enabled=False, message=self.last_error)

    def begin(self, port, *, identify=False, replace=False):
        self.require_live()
        with self.lock:
            if self.pending and self.pending["deadline"] > time.monotonic():
                raise ValueError("Finish the Google sign-in already open in your browser.")
            config = self.load()
            client = config.get("client")
            if not client:
                raise ValueError("Configure a Google Desktop OAuth client first.")
            token = config.get("token")
            if token and not token.get("revoked") and not replace:
                return
            if not 1 <= port <= 65535:
                raise ValueError("Use the local dashboard TCP address to connect Google.")
            redirect = f"http://127.0.0.1:{port}/api/google/callback"
            state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(64)
            challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
            scope = READ + (" openid email" if identify else "")
            query = urlencode(dict(client_id=client["client_id"], redirect_uri=redirect, response_type="code",
                                   state=state, code_challenge=challenge, code_challenge_method="S256", scope=scope,
                                   access_type="offline", prompt="consent select_account"))
            self.pending = dict(state=state, verifier=verifier, redirect=redirect, scope=scope,
                                deadline=time.monotonic() + 300)
            self.last_error = ""
            try:
                opened = self.open_browser("https://accounts.google.com/o/oauth2/v2/auth?" + query)
            except (OSError, webbrowser.Error):
                opened = False
            if not opened:
                self.pending = None
                raise ValueError("Windows could not open the system browser for Google sign-in.")

    @staticmethod
    def token_record(result, fallback=None):
        previous = fallback or {}
        scopes = result.get("scope", " ".join(previous.get("scopes", []))).split()
        if not {READ, WRITE}.intersection(scopes):
            raise ValueError("Google did not grant spreadsheet reading permission. Reconnect and allow Sheets access.")
        if not result.get("access_token"):
            raise ValueError("Google did not return an access token.")
        if not (refresh := result.get("refresh_token") or previous.get("refresh_token")):
            raise ValueError("Google did not grant offline access. Reconnect and approve consent again.")
        return dict(access_token=result["access_token"], refresh_token=refresh, scopes=scopes,
                    expires_at=time.time() + max(0, int(result.get("expires_in", 0)) - 60), email=previous.get("email"))

    def callback(self, state, code, error):
        self.require_live()
        with self.lock:
            pending = self.pending
            if not pending or pending["deadline"] <= time.monotonic() or not secrets.compare_digest(
                    (state or "").encode(), pending["state"].encode()):
                return "Google sign-in session is invalid or expired. Return to ContentFlow and reconnect."
            self.exchanging = True
            self.pending = None
            try:
                config = self.load()
                if error in {"admin_policy_enforced", "org_internal"}:
                    raise ValueError("Google Workspace policy blocked authorization. Ask your administrator to review this OAuth app and account.")
                if error == "access_denied":
                    raise ValueError("Google Sheets access denied (403). Notebook sign-in and saved spreadsheets are unaffected. If the app is in Testing, ask the app owner to add this account under Audience → Test users. For a Workspace policy restriction, contact your administrator.")
                if error or not code:
                    raise ValueError("Google authorization was cancelled or denied.")
                result = self.request(TOKEN_URL, data=config["client"] | dict(grant_type="authorization_code",
                                      redirect_uri=pending["redirect"], code_verifier=pending["verifier"], code=code))
                token = self.token_record(result)
                if READ not in token["scopes"]:
                    raise ValueError("Google did not grant the requested read-only Sheets scope. Reconnect and allow Sheets access.")
                if EMAIL in token["scopes"] or "email" in token["scopes"]:
                    try:
                        profile = self.request("https://openidconnect.googleapis.com/v1/userinfo",
                                               token=token["access_token"])
                        if profile.get("email_verified") is True:
                            token["email"] = profile.get("email")
                    except ValueError:
                        pass
                self.save(config | {"token": token})
                return "Google account connected. You can close this tab and return to ContentFlow."
            except ValueError as exc:
                self.last_error = str(exc)
                return "Google authorization did not complete. Return to ContentFlow for details."
            finally:
                self.exchanging = False

    def cancel(self):
        self.require_live()
        with self.lock:
            if self.pending:
                self.pending = None
                self.last_error = "Google sign-in cancelled. Any existing Sheets connection was kept."

    def access_token(self, *, rejected=None, force_refresh=False):
        self.require_live()
        with self.lock:
            config = self.load()
            token = config.get("token")
            if not token:
                raise ValueError("Connect your Google Account in ContentFlow before reading a spreadsheet.")
            if token.get("revoked"):
                raise ExpiredConnection("Google authorization expired or was revoked. Reconnect your account.")
            if force_refresh or token["expires_at"] <= time.time() or rejected == token["access_token"]:
                try:
                    result = self.request(TOKEN_URL, data=config["client"] | dict(grant_type="refresh_token",
                                          refresh_token=token["refresh_token"]))
                    token = self.token_record(result, token)
                except ExpiredConnection:
                    self.save(config | {"token": token | {"revoked": True}})
                    raise
                self.save(config | {"token": token})
            return token["access_token"]

    def disconnect(self):
        self.require_live()
        with self.lock:
            config = self.load()
            token = config.pop("token", None)
            self.pending = None
            self.last_error = ""
            self.save(config)
            if token:
                try:
                    self.request("https://oauth2.googleapis.com/revoke", data={"token": token["refresh_token"]})
                except ValueError:
                    self.last_error = "Disconnected locally. Google could not confirm revocation. Review access in your Google Account."
