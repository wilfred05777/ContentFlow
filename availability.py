"""Account-wide service observations. No inferred budget or automatic reset."""
import json
import re
from datetime import UTC, datetime

LIMITS = {
    "weekly": r"weekly (?:AI )?(?:usage )?(?:limit|quota) (?:has been )?reached",
    "general": r"(?:general )?AI usage (?:limit|quota) (?:has been )?reached",
    "video": r"video (?:overview|generation) (?:quota|limit) (?:has been )?reached|(?:reached|exceeded) (?:your|the) (?:daily )?(?:limit|quota) for video(?: generation| overviews)?",
}
RESET = re.compile(r"(?:resets?|try again)(?: at| on)?\s+(\d{4}-\d\d-\d\d[T ]\d\d:\d\d(?::\d\d)?(?:Z|[+-]\d\d:\d\d))", re.I)


def restriction(text):
    for kind, pattern in LIMITS.items():
        match = re.search(pattern, text, re.I)
        if match:
            reset = RESET.search(text)
            stamp = None
            if reset:
                try:
                    stamp = datetime.fromisoformat(reset[1]).astimezone(UTC).isoformat()
                except ValueError:
                    pass
            return dict(kind=kind, message=match[0], reset=stamp)


def current(db, email):
    if not email:
        return None
    row = db.execute("""SELECT detail FROM events WHERE status='availability'
                        AND json_extract(detail,'$.account')=? ORDER BY id DESC LIMIT 1""",
                     (email.casefold(),)).fetchone()
    return json.loads(row[0]) if row else None


def observe(store, settings, info, batch=None):
    email = settings.get("verified_account")
    if not email:
        return
    with store.transaction() as db:
        db.execute("BEGIN IMMEDIATE")
        data = dict(info, account=email.casefold(), profile=settings["notebook_profile"],
                    observed=datetime.now(UTC).isoformat())
        store._event(db, "availability", batch=batch, detail=json.dumps(data))


def require_generation(db, email):
    info = current(db, email)
    if info and info["kind"] != "reviewed":
        raise ValueError(info["message"] + ". Check provider availability and confirm recovery in Google Accounts.")
