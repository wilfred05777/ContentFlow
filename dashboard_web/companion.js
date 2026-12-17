"use strict";
const workspacePanel = $("workspace-panel");
const companionMessages = {
  idle: "Companion connected. Verify the Notebook account in this window.",
  checking: "Checking the Companion tab. Complete any Google sign-in there.",
  sign_in: "Notebook authentication required. Sign in in the Companion tab.",
  unknown: "Notebook identity unavailable. Complete any sign-in and return to the Notebook homepage.",
  verified: "Notebook account verified. Keep this dashboard and the verification tab open during execution.",
  blocked: "Workspace stopped. Inspect the affected job, reconnect and verify before retrying.",
  mismatch: "Accounts differ. Select the intended account in the Notebook tab and verify again.",
  closed: "The Notebook tab closed. Verify again to open it.",
  restricted: "Google access is restricted. Resolve this in the Notebook tab.",
  capacity: "Notebook capacity reached. Resolve the limit on this account, reconnect and verify.",
  quota: "Generation allowance reached. Wait for service availability, then reconnect and verify.",
  identity_unavailable: "Chrome profile email unavailable. Check Chrome sign-in."
};
let pollingWorkspace = false;

function displayWorkspace(result) {
  const bridge = workspacePanel.dataset.bridge;
  const connected = result.state !== "disconnected" && bridge === "connected";
  $("workspace-install").hidden = connected;
  $("workspace-status").textContent = connected ? companionMessages[result.state] :
    bridge === "error" ? "Companion disconnected. Reconnect the browser or reload the extension." :
    bridge ? "Companion detected. Click its Chrome toolbar icon to pair or reconnect." :
    "Chrome Companion missing. Install it in this Chrome profile.";
  $("workspace-email").textContent = connected ?
    "Chrome: " + (result.email || "identity unavailable") + " · Notebook: " + (result.notebook || "unverified") : "";
  const previous = workspaceConnection;
  workspaceConnection = connected ? {...result, selected:result.notebook_profile} : null;
  if (connected && !result.adapter) $("workspace-status").textContent =
    "Execution adapter unavailable. Reload ContentFlow Chrome Companion in chrome://extensions, then reload this dashboard.";
  if (previous?.selection_revision !== workspaceConnection?.selection_revision ||
      previous?.verified !== workspaceConnection?.verified) {
    refreshVerifiedPlan();
    selected.clear();
  }
  $("use-dedicated").disabled = $("workspace-reconnect").disabled = Boolean(state && active() && result.controls);
  $("workspace-verify").disabled = $("workspace-open").disabled = !connected;
  if (state) { updateQuickStart(); selectionUI(); }
}

async function pollWorkspace() {
  if (!state || pollingWorkspace) return;
  workspacePanel.hidden = !workspaceMode();
  $("advanced-notebook").hidden = !state.live;
  if (!workspaceMode()) return;
  pollingWorkspace = true;
  try {
    if (!workspaceSession) {
      const data = await api("companion/session", "POST");
      if (!workspaceMode()) return;
      workspacePanel.dataset.session = workspaceSession = data.session;
    }
    const session = workspaceSession;
    const result = await api("companion/status", "POST");
    if (workspaceSession !== session) return;
    if (workspaceMode()) {
      const previous = $("workspace-email").textContent;
      displayWorkspace(result);
      if (previous !== $("workspace-email").textContent && quickPlan) drawExecutionGroups();
    }
  } catch (error) {
    displayWorkspace({state:"disconnected"});
    $("workspace-status").textContent = error.message;
  } finally {
    pollingWorkspace = false;
  }
}

$("workspace-reconnect").onclick = () => location.reload();
$("use-dedicated").checked = false;
$("use-dedicated").onchange = perform(async () => {
  $("legacy-controls").hidden = !$("use-dedicated").checked;
  workspacePanel.hidden = !workspaceMode();
  delete workspacePanel.dataset.session;
  workspaceSession = "";
  workspaceConnection = null;
  selected.clear();
  invalidateQuick(false);
  draftPlan = null;
  $("approve-plan").disabled = true;
  await Promise.all([refresh(), refreshNotebook(), pollWorkspace()]);
});
window.setInterval(pollWorkspace, 1500);
pollWorkspace();

let availabilityRequest = "", lastRestriction = null;
function showAccountStatus() {
  const account = executionConnection();
  $("switch-account").hidden = !state?.live;
  $("switch-account").textContent = workspaceMode() ? "Switch Google Account" : "Manage Notebook account";
  $("switch-account").disabled = Boolean(state && active());
  $("current-account").textContent = !state?.live ? "Demo" : account?.verified ?
    "Verified - " + account.verified_account : "Notebook unverified";
  const key = account?.verified ? JSON.stringify([account.selected, account.selection_revision, state?.batch?.status, state?.batch?.id]) : "";
  if (key === availabilityRequest) return;
  availabilityRequest = key;
  lastRestriction = null;
  $("review-limit").hidden = true;
  $("availability").textContent = key ? "Generation availability unknown until checked by Google." : "";
  if (!key) return;
  api("availability").then(info => {
    if (key !== availabilityRequest) return;
    if (!info || info.kind === "reviewed") { lastRestriction = null; return; }
    lastRestriction = info;
    $("availability").textContent = info.message + " - " + timestamp(info.observed).textContent +
      (info.reset ? " - Resets " + timestamp(info.reset).textContent + " Manila" : " - Reset time unavailable");
    $("review-limit").hidden = active();
  }).catch(error => { if (key === availabilityRequest) $("availability").textContent = error.message; });
}
$("review-limit").onclick = perform(async () => {
  if (!confirm("Has Google restored generation for " + lastRestriction.account + "? This clears the local hold only.")) return;
  await api("availability/review?" + new URLSearchParams({selection_revision:executionConnection().selection_revision,
    observed:lastRestriction.observed}), "POST");
  lastRestriction = null;
  availabilityRequest = readinessKey = "";
  $("quick-approval").checked = false;
  updateQuickStart();
});
$("accounts-nav").onclick = () => {
  show("quick");
  $(workspaceMode() ? "workspace-panel" : "advanced-notebook").scrollIntoView({block:"center"});
};
$("switch-account").onclick = () => {
  $("accounts-nav").click();
  $("advanced-notebook").open = true;
  if (!workspaceMode()) $("notebook-switch").click();
  else {
    $("notice").textContent = "Pair the intended Chrome window, or select a dedicated browser below.";
    $("use-dedicated").focus();
  }
};
