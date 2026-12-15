"use strict";

let notebookRequest = 0;

function drawNotebookConnection() {
  if (!notebookConnection) return;
  const {profiles, selected, busy, message, account, state: status} = notebookConnection;
  const live = state?.live ?? (status !== "unavailable");
  const locked = !live || busy || Boolean(state && active());
  const select = $("notebook-profile");
  if (select.value !== selected || select.options.length !== profiles.length ||
      profiles.some((profile, index) => select.options[index]?.text !== profile.name)) {
    setOptions(select, profiles.map(profile => [profile.id, profile.name]), selected);
  }
  const verified = notebookConnection.verified_account;
  const last = notebookConnection.verified_at;
  $("notebook-status").textContent = [message, account && account !== verified ? "Observed " + account : "",
    verified ? "Bound account " + verified : "No verified identity.",
    last ? "Last verified " + dateTime.format(new Date(last)) : ""].filter(Boolean).join(" ");
  for (const id of ["notebook-switch", "notebook-profile", "notebook-verify", "notebook-test", "notebook-open", "notebook-add-button", "notebook-rename-button"]) {
    $(id).disabled = locked;
  }
  const disconnected = status === "disconnected";
  if (disconnected) for (const id of ["notebook-test", "notebook-open", "notebook-verify"]) $(id).disabled = true;
  $("notebook-disconnect").disabled = locked;
  $("notebook-disconnect").textContent = disconnected ? "Reconnect profile" : "Disconnect profile";
  $("notebook-disconnect").onclick = perform(async () => {
    await api(disconnected ? "notebook/profiles/" + selected + "/select" : "notebook/disconnect", "POST");
    invalidateQuick();
    await refreshNotebook();
  });
  $("notebook-close").hidden = !busy;
  $("notebook-help").textContent = state && active() ? "Wait for the active batch to close before changing Notebook profiles."
    : "Use Switch Google Account to sign in or reuse a Gemini Notebook session. Only use accounts authorized for this project.";
}

async function refreshNotebook() {
  const version = ++notebookRequest;
  const result = await api("notebook/status");
  if (version !== notebookRequest) return;
  const previous = notebookConnection;
  notebookConnection = result;
  if (!workspaceMode() && previous && (result.selected !== previous.selected || result.selection_revision !== previous.selection_revision || result.verified !== previous.verified)) {
    invalidateQuick();
    selected.clear();
    if (state) renderJobs();
    $("notice").textContent = "Notebook connection changed. Preview records again before approving a batch.";
  }
  drawNotebookConnection();
  if (state) {
    updateQuickStart();
    selectionUI();
  }
}

const picker = $("account-picker");
$("notebook-switch").onclick = () => {
  const profiles = notebookConnection.profiles.map(p => [p.id, p.email ? p.name + " (" + p.email + ")" : p.name]);
  setOptions($("account-choice"), [["", "Choose an account"], ...profiles, ["new", "Add another account"]], "");
  $("account-label").value = "";
  $("account-choice").onchange();
  $("account-error").textContent = "";
  picker.showModal();
};
$("account-choice").onchange = () => {
  const adding = $("account-choice").value === "new";
  $("account-new").hidden = $("account-label").disabled = !adding;
  if (adding) $("account-label").focus();
};
$("account-cancel").onclick = () => picker.close();
async function connectNotebookAccount(choice) {
  try {
    return await api("notebook/switch-account", "POST", choice);
  } catch (error) {
    // A running pre-hotfix server can serve newer static assets. Its generic
    // action route rejects this path before any profile operation runs.
    const issue = error.issue;
    if (error.status !== 422 || issue?.type !== "literal_error" ||
        issue.loc?.join(".") !== "path.action" || issue.input !== "switch-account") throw error;
  }

  const key = choice.key || (await api("notebook/profiles", "POST", choice)).id;
  if (!key) throw new Error("No Notebook profile was returned. Reload and select the saved profile.");
  const selected = await api("notebook/profiles/" + encodeURIComponent(key) + "/select", "POST");
  if (selected.selected !== key) throw new Error("Profile selection changed. Select the intended account again.");
  const check = await api("notebook/verify", "POST");
  if (check.selected !== key) throw new Error("Profile changed during verification. Check the selected account again.");
}

$("account-connect").onsubmit = async event => {
  event.preventDefault();
  const choice = $("account-choice").value;
  $("account-submit").disabled = true;
  try {
    const name = $("account-label").value.trim();
    if (choice === "new" && !name) throw new Error("Enter a profile label.");
    if (choice === "new" && notebookConnection.profiles.some(p => p.name.toLowerCase() === name.toLowerCase())) {
      throw new Error("That profile already exists. Choose it from Saved Notebook accounts to reconnect.");
    }
    await connectNotebookAccount(choice === "new" ? {name} : {key: choice});
    invalidateQuick();
    picker.close();
    await refreshNotebook();
  } catch (error) {
    (picker.open ? $("account-error") : $("notice")).textContent = error.message;
  } finally {
    $("account-submit").disabled = false;
  }
};

$("notebook-profile").onchange = perform(async () => {
  invalidateQuick();
  try {
    await api("notebook/profiles/" + $("notebook-profile").value + "/select", "POST");
  } finally {
    await refreshNotebook();
  }
});

$("notebook-add").onsubmit = perform(async event => {
  const form = event.currentTarget;
  const result = await api("notebook/profiles", "POST", Object.fromEntries(new FormData(form)));
  form.reset();
  await refreshNotebook();
  $("notice").textContent = "Notebook profile added. Select " + notebookProfileName(result.id) + " to use it.";
});

$("notebook-rename").onsubmit = perform(async event => {
  const form = event.currentTarget;
  await api("notebook/profiles/" + notebookConnection.selected, "PUT", Object.fromEntries(new FormData(form)));
  form.reset();
  await refreshNotebook();
});

for (const action of ["test", "verify", "open", "close"]) {
  $("notebook-" + action).onclick = perform(async () => {
    await api("notebook/" + action, "POST");
    await refreshNotebook();
  });
}

refreshNotebook().catch(error => { $("notebook-status").textContent = error.message; });
window.setInterval(() => {
  if (!$("quick").hidden || !$("jobs").hidden || notebookConnection?.busy) {
    refreshNotebook().catch(error => { $("notebook-status").textContent = error.message; });
  }
}, 1500);
