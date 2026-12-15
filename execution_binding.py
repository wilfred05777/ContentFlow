"""Shared live approval checks. No browser or remote service access."""
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from config import BrowserConfig
from job_store import DEFAULT_NOTEBOOK_PROFILE
from output_paths import project_output


def record_check(store, key, state, account=None):
    bindings = store.settings().get("notebook_bindings", {})
    prior = bindings.get(key, {})
    current = {**prior, "state": state}
    if state in {"ready", "homepage"}:
        if not account:
            current["state"] = "unverified"
        elif prior.get("account") and prior["account"].casefold() != account.casefold():
            current["state"] = "mismatch"
        else:
            current.update(account=account.casefold(), verified_at=datetime.now(UTC).isoformat())
    bindings[key] = current
    store.save_settings({"notebook_bindings": bindings, "selection_revision": uuid4().hex})
    return current


def binding(settings, *, required=False):
    key = settings.get("notebook_profile", DEFAULT_NOTEBOOK_PROFILE)
    saved = settings.get("notebook_bindings", {}).get(key, {})
    status = saved.get("state", "untested")
    if settings.get("notebook_disconnected"):
        status = "disconnected"
    if key != DEFAULT_NOTEBOOK_PROFILE and key not in settings.get("notebook_profiles", {}):
        status = "unavailable"
    if status in {"ready", "homepage"}:
        try:
            if not BrowserConfig().profile_path(key).is_dir():
                status = "unavailable"
        except (OSError, ValueError):
            status = "unavailable"
    verified = bool(status in {"ready", "homepage"} and saved.get("account") and saved.get("verified_at"))
    if required and not verified:
        raise ValueError(f"Notebook profile is {status}. Select its dedicated browser, resolve any restriction and verify the account.")
    return dict(notebook_profile=key, verified_account=saved.get("account"), verified_at=saved.get("verified_at"),
                verification_status=status, verified=verified, selection_revision=settings.get("selection_revision"))


def check_binding(snapshot, settings, *, preview):
    current = binding(settings, required=True)
    if snapshot.get("notebook_profile") != current["notebook_profile"]:
        raise ValueError("Select the Notebook profile approved for these records.")
    if not snapshot.get("verified") or snapshot.get("verified_account") != current["verified_account"]:
        raise ValueError("The approved account is unverified or different. Verify the original account and preview again.")
    if preview and snapshot.get("selection_revision") != current["selection_revision"]:
        raise ValueError("Project, account selection or verification changed. Preview and approve again.")
    return current


def check_project(db, project, settings, snapshot, *, live):
    expected = project_output(project, settings, live=live)
    if snapshot:
        config = snapshot["config"]
        owner = db.execute("SELECT project_id FROM data_sources WHERE id=?", (config["source_id"],)).fetchone()
        if not owner or owner[0] != project["id"] or snapshot.get("project_id", project["id"]) != project["id"]:
            raise ValueError("The spreadsheet belongs to another project. Select or import it in the intended project.")
        if snapshot["project_prefix"] != project["prefix"] or snapshot.get("project_name", project["name"]) != project["name"]:
            raise ValueError("Project changed. Preview the records again.")
        if live or snapshot.get("quick"):
            planned = project_output({**project, "output_dir": snapshot["output_setting"]}, settings, live=live)
            if planned != expected or Path(snapshot["output_dir"]) != expected:
                raise ValueError("Output does not match the project. Review Projects and preview again.")
            template = config.get("filename_template")
            if template and not template.startswith("{sequence}-{prefix}-"):
                raise ValueError("Use a project filename beginning with {sequence}-{prefix}-.")
    for other in db.execute("SELECT prefix,output_dir FROM projects WHERE id<>?", (project["id"],)):
        other_path = project_output(dict(other), settings, live=live)
        if expected == other_path or other_path in expected.parents or expected in other_path.parents:
            raise ValueError("Project output folders overlap. Choose separate folders in Projects.")
    return expected

