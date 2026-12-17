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
let pollingWorkspace = false, workspaceEpoch = 0;

function resetWorkspace() {
  workspaceEpoch++;
  workspaceSession = "";
  delete workspacePanel.dataset.session;
  if (workspacePanel.dataset.bridge) workspacePanel.dataset.bridge = "installed";
  displayWorkspace({state:"disconnected"});
  $("workspace-status").textContent = "Reconnecting. Keep the Notebook homepage open, then verify both accounts.";
  updateQuickStart();
}

function displayWorkspace(result) {
  const bridge = workspacePanel.dataset.bridge;
  const connected = result.state !== "disconnected" && bridge === "connected";
  const expected = result.expected_adapter || "unknown";
  const reported = result.reported_adapter || "not reported";
  const compatible = Boolean(result.adapter && result.adapter === expected && reported === expected);
  const verified = connected && compatible && result.identity_verified && result.verified;
  const details = $("workspace-diagnostics");
  details.replaceChildren();
  for (const [name, value] of [
    ["Backend version", result.backend_version || "unknown"],
    ["Extension version", result.extension_version || "not reported"],
    ["Dashboard bridge", workspacePanel.dataset.companionVersion || bridge || "missing"],
    ["Expected adapter", expected], ["Reported adapter", reported],
    ["Pairing", !result.paired ? "Awaiting pairing" : connected ? "Connected" : "Heartbeat pending"],
    ["Notebook verification", connected && result.identity_verified ? "Verified" : connected ? result.state : "Unverified"],
    ["Last successful heartbeat", result.heartbeat ? new Date(result.heartbeat).toLocaleString() : "None"]
  ]) details.append(node("dt", name), node("dd", value));
  $("workspace-install").hidden = connected;
  $("workspace-status").textContent = connected ? companionMessages[result.state] :
    bridge === "checking" ? "Checking the Notebook account. Wait for a fresh report." :
    bridge === "connected" ? "Heartbeat overdue. Return to the Notebook homepage or reconnect the browser." :
    bridge === "error" ? "Companion disconnected. Reconnect the browser. If needed, reload Companion and then this page." :
    bridge ? "Companion detected. Click its Chrome toolbar icon to pair or reconnect." :
    "Chrome Companion missing. Install it in this Chrome profile.";
  $("workspace-email").textContent = connected ?
    "Chrome: " + (result.email || "identity unavailable") + " · Notebook: " + (result.notebook || "unverified") : "";
  const previous = workspaceConnection;
  workspaceConnection = connected ? {...result, verified, selected:result.notebook_profile} : null;
  if (!result.backend_version && result.state !== "checking" && workspaceSession)
    $("workspace-status").textContent = "The running backend lacks version diagnostics. Stop the dashboard with Ctrl+C, restart ContentFlow 0.4.4 and reload this page.";
  else if (connected && !compatible) $("workspace-status").textContent =
    (result.identity_verified ? "Notebook identity verified. " : companionMessages[result.state] + " ") +
    "Execution blocked. Expected " + expected + ", received " + reported +
    ". Reload Companion 0.4.4 in chrome://extensions, then click its toolbar icon here. Restart the dashboard if the backend version is unknown.";
  else if (connected && (!result.extension_version || result.extension_version !== result.backend_version)) $("workspace-status").textContent +=
    " Older Companion detected. Reload version 0.4.4 for version diagnostics.";
  if (previous?.selection_revision !== workspaceConnection?.selection_revision ||
      previous?.verified !== workspaceConnection?.verified) {
    refreshVerifiedPlan();
    selected.clear();
  }
  $("use-dedicated").disabled = $("workspace-reconnect").disabled = Boolean(state && active()) || quickBusy;
  $("workspace-verify").disabled = $("workspace-open").disabled = !connected;
  if (state) { updateQuickStart(); selectionUI(); }
}

async function pollWorkspace() {
  if (!state || pollingWorkspace) return;
  workspacePanel.hidden = !workspaceMode();
  $("advanced-notebook").hidden = !state.live;
  if (!workspaceMode()) return;
  const epoch = workspaceEpoch;
  pollingWorkspace = true;
  try {
    if (workspacePanel.dataset.bridge === "expired" && !active() && !quickBusy) {
      resetWorkspace();
      return;
    }
    if (!workspaceSession) {
      const data = await api("companion/session", "POST");
      if (!workspaceMode() || epoch !== workspaceEpoch) return;
      workspacePanel.dataset.session = workspaceSession = data.session;
    }
    const session = workspaceSession;
    const bridge = workspacePanel.dataset.bridge;
    const result = await api("companion/status", "POST");
    if (bridge !== workspacePanel.dataset.bridge) return;
    if (workspaceSession !== session || epoch !== workspaceEpoch) return;
    if (workspaceMode()) {
      const previous = $("workspace-email").textContent;
      displayWorkspace(result);
      if (previous !== $("workspace-email").textContent && quickPlan) drawExecutionGroups();
    }
  } catch (error) {
    if (epoch !== workspaceEpoch || !workspaceMode()) return;
    if (error.status === 410 && !active() && !quickBusy) {
      resetWorkspace();
      return;
    }
    displayWorkspace({state:"disconnected"});
    $("workspace-status").textContent = error.message;
    updateQuickStart();
  } finally {
    pollingWorkspace = false;
    if (epoch !== workspaceEpoch) setTimeout(pollWorkspace, 250);
  }
}

$("workspace-reconnect").onclick = () => {
  if (active() || quickBusy) return;
  resetWorkspace();
  pollWorkspace();
};
$("workspace-verify").addEventListener("click", () => {
  workspaceEpoch++;
  workspacePanel.dataset.bridge = "checking";
  displayWorkspace({state:"checking"});
});
document.addEventListener("visibilitychange", () => {
  if (!document.hidden) pollWorkspace();
});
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
    "Verified - " + account.verified_account : account?.identity_verified ?
      "Notebook verified - " + account.notebook + " (execution blocked)" : "Notebook unverified";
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
