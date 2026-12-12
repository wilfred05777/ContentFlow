"use strict";

let notebookRequest = 0;

function drawNotebookConnection() {
  if (!notebookConnection) return;
  const {profiles, selected, busy, message, account, state: status} = notebookConnection;
  const live = status !== "unavailable";
  const locked = !live || busy || Boolean(state && active());
  const select = $("notebook-profile");
  if (select.value !== selected || select.options.length !== profiles.length ||
      profiles.some((profile, index) => select.options[index]?.text !== profile.name)) {
    setOptions(select, profiles.map(profile => [profile.id, profile.name]), selected);
  }
  $("notebook-status").textContent = [message, account || (["ready", "homepage", "capacity", "quota"].includes(status)
    ? "Account email could not be confirmed." : "")].filter(Boolean).join(" ");
  for (const id of ["notebook-profile", "notebook-test", "notebook-open", "notebook-add-button", "notebook-rename-button"]) {
    $(id).disabled = locked;
  }
  $("notebook-close").hidden = !busy;
  $("notebook-help").textContent = state && active() ? "Wait for the active batch to close before changing Notebook profiles."
    : "Use one Google account per profile. Sign in or out in the Notebook browser. Select a different profile only for work authorized for that account.";
}

async function refreshNotebook() {
  const version = ++notebookRequest;
  const result = await api("notebook/status");
  if (version !== notebookRequest) return;
  const previous = notebookConnection?.selected;
  notebookConnection = result;
  if (previous && result.selected !== previous) {
    invalidateQuick();
    $("notice").textContent = "Notebook profile selected. Preview records again before approving a batch.";
  }
  drawNotebookConnection();
  if (state) {
    updateQuickStart();
    selectionUI();
  }
}

$("notebook-profile").onchange = perform(async () => {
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

for (const action of ["test", "open", "close"]) {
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
