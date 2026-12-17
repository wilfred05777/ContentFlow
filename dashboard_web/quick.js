"use strict";

const quickRoles = {
  sequence: "Sequence", source_url: "Blog or source URL", prompt: "Generation prompt",
  label: "Topic (optional)", notebook_url: "Notebook URL", title: "Expected artifact title (optional)"
};
const quickManualFields = ["Sequence", "Topic", "Blog URL", "Generation prompt", "Notebook URL", "Artifact title"];
const quickPicked = new Set();
let quickSheets = [], quickPlan = null, quickRevision = 0, quickSourceRequest = 0;
let quickBusy = false, sourceRefreshing = false, manualRows = [];

function updateQuickOutputHint() {
  const project = state?.projects.find(item => item.id === projectId);
  if (project) $("quick-output").value = project.output_dir || state.settings.output_dir + "/" + project.prefix;
}

let readinessRequest = 0;
let readinessKey = "", readinessError = "";
function reviewSelection(account) {
  const rows = [...quickPicked].sort((a,b) => a-b);
  const body = {rows, notebook_profile:quickPlan.notebook_profile, confirm_source:$("source-confirm").checked};
  const key = JSON.stringify([quickPlan.id, account.selection_revision, body]);
  if (key !== readinessKey) {
    readinessKey = key;
    $("quick-approval").checked = false;
    readinessError = "Checking selected records and account...";
    const request = ++readinessRequest;
    api(workspacePath()+"quick/"+quickPlan.id+"/readiness","POST",body)
      .then(result => result.ready ? "" : "Preview the records again.", error => error.message)
      .then(message => {
        if (request !== readinessRequest || key !== readinessKey) return;
        readinessError = message;
        updateQuickStart();
      });
  }
  return readinessError;
}

function refreshVerifiedPlan() {
  $("quick-approval").checked = false;
  const account = executionConnection();
  if (quickPlan && !quickBusy && !sourceRefreshing && account?.verified && !account.busy &&
      (quickPlan.selection_revision !== account.selection_revision ||
       quickPlan.notebook_profile !== account.selected || quickPlan.verified_account !== account.verified_account))
    previewRecords(recordPage?.page || 1);
}

function updateQuickStart() {
  const live = Boolean(state?.live);
  if (typeof showAccountStatus === "function") showAccountStatus();
  const generating = $("quick-operation").value === "queue_video";
  $("quick-format").textContent = generating ? "Short Video Overview" : "Existing completed Video Overview";
  const account = executionConnection();
  const shared = Boolean(quickPlan?.other_projects.length && !$("source-confirm").checked);
  const stale = !quickPlan?.verified || quickPlan.selection_revision !== account?.selection_revision ||
    quickPlan.notebook_profile !== account?.selected || quickPlan.verified_account !== account?.verified_account;
  let reason = quickBusy ? "Starting batch..." : active() ? "Wait for the active batch to finish." :
    sourceRefreshing ? "Wait for the source refresh." :
    !quickPlan || quickPlan.project_id !== projectId || !$("record-list").hasAttribute("data-ready") ?
      "Preview the records for this project." :
    quickPlan.missing_sequences.length ? "Resolve missing sequence numbers." :
    !quickPicked.size ? "Select at least one eligible record." :
    live && account?.busy ? "Wait for Notebook verification." :
    live && !account?.verified ? (workspaceMode() ? $("workspace-status").textContent : $("notebook-status").textContent) || "Verify your Notebook account." :
    live && stale ? "Preview again for the verified account." :
    live && shared ? "Confirm the shared spreadsheet belongs to this project." : "";
  if (!reason && live) reason = reviewSelection(account);
  else readinessKey = "";
  if (reason && !quickBusy) $("quick-approval").checked = false;
  $("quick-approval-label").hidden = !live || !quickPicked.size;
  $("quick-approval").disabled = Boolean(reason);
  if (!reason && live && !$("quick-approval").checked) reason = "Awaiting approval. Review this plan and check the authorization box.";
  $("quick-start").disabled = Boolean(reason);
  if (workspaceMode()) $("workspace-readiness").textContent =
    "Execution readiness: " + (reason || "Ready to start batch.");
  $("quick-policy").textContent = (!live ? "Demo mode. Downloads are synthetic MP4 test fixtures. " :
    (quickPlan?.quick.generate_later ? "Generate later only. " : "") + (workspaceMode() ? "Current Chrome workspace" : notebookProfileName()) + (generating ?
      ". Create or resume notebooks, import sources, submit Shorts and download. " :
      ". Download existing completed videos only. ")) + (reason || "Ready to start batch.");
  if (typeof drawExecutionGroups === "function") drawExecutionGroups();
}

function invalidateQuick(clear = true) {
  quickRevision++;
  quickPlan = null;
  $("source-confirm").checked = false;
  if (clear) quickPicked.clear();
  $("quick-approval").checked = false;
  $("quick-results").hidden = true;
  $("record-list").removeAttribute("data-ready");
  $("quick-preview").disabled = $("quick-sheet").value === "";
  $("quick-summary").textContent = "";
  $("quick-start-error").hidden = true;
  $("quick-start-recovery").hidden = true;
  updateQuickStart();
}

function clearQuick() {
  quickSourceRequest++;
  invalidateQuick();
  $("quick-config").reset();
  $("quick-upload-form").reset();
  $("source-ownership").textContent = "";
  $("record-status").value = $("record-search").value = "";
  $("record-feedback").textContent = "";
  $("quick-rows").replaceChildren();
  $("record-cards").replaceChildren();
  $("record-dialog").close();
  recordPage = null;
  $("quick-project-form").hidden = true;
  $("quick-operation").value = "queue_video";
  $("quick-source").replaceChildren();
  quickSheets = [];
  drawQuickWorksheet();
  clearManualRows();
}

async function loadQuickSources(reset) {
  const path = workspacePath(), select = $("quick-source");
  const preset = reset ? await api(path + "quick/preset") : null;
  if (path !== workspacePath()) return;
  const current = select.value;
  const favorite = sourceList.find(source => source.sheets.some(sheet => sheet.name.trim().toLowerCase() === "reels fbe"));
  setOptions(select, [["", "Choose a spreadsheet"], ...sourceList.map(source => [source.id, source.name])],
    reset ? preset?.source_id || favorite?.id || sourceList[0]?.id : current);
  updateQuickOutputHint();
  if (reset && !preset) {
    const project = state.projects.find(p => p.id === projectId);
    $("quick-size").value = project?.default_batch_size || 1;
    $("quick-concurrency").value = 1;
  }
  if (reset || !quickSheets.length || current !== select.value) {
    if (preset) {
      $("quick-operation").value = preset.operation;
      $("quick-size").value = preset.batch_size;
      $("quick-concurrency").value = preset.concurrency;
      $("quick-filename").value = preset.filename_template;
    }
    await chooseQuickSource(select.value, preset);
  }
}

async function chooseQuickSource(id, preset = null, preferredSheet = null) {
  const select = $("quick-source"), request = ++quickSourceRequest, path = workspacePath();
  updateQuickOutputHint();
  select.value = id;
  $("source-ownership").textContent = "";
  quickSheets = [];
  $("quick-sheet").replaceChildren();
  drawQuickWorksheet();
  if (!select.value) return;
  const data = await api(path + "quick/source/" + select.value);
  if (request !== quickSourceRequest || path !== workspacePath()) return;
  quickSheets = data.worksheets;
  $("source-ownership").textContent = data.other_projects?.length
    ? "Also imported in " + data.other_projects.join(", ") + ". Review project ownership before selecting records. Switch projects to use an existing copy, or upload the original in the intended project."
    : "";
  const saved = preset?.source_id === Number(select.value) && quickSheets[preset.sheet] ? preset : null;
  setOptions($("quick-sheet"), quickSheets.map((sheet, index) => [index, sheet.name]),
    saved?.sheet ?? preferredSheet ?? data.recommended);
  quickGoogle.useSource(sourceList.find(source => source.id === Number(select.value)));
  drawQuickWorksheet(saved);
}

function drawQuickWorksheet(preset = null) {
  const sheet = $("quick-sheet").value === "" ? null : quickSheets[Number($("quick-sheet").value)];
  const saved = sourceList.find(item => item.id === Number($("quick-source").value))?.sheets[Number($("quick-sheet").value)];
  $("snapshot-info").textContent = !saved ? "Select a saved source or import records. Google Sheets is optional."
    : "Saved local snapshot" + (saved.refreshed_at ? " · Last refreshed " + saved.refreshed_at :
      saved.imported_at ? " · Imported " + saved.imported_at : " · Import time unavailable");
  if (!preset && sheet?.mapping?.operation === $("quick-operation").value) preset = sheet.mapping;
  $("generate-later").checked = false;
  $("generate-later").disabled = $("quick-operation").value !== "queue_video";
  $("quick-header").value = preset?.header ?? sheet?.header ?? 0;
  $("quick-first").value = preset?.start ?? sheet?.start ?? 1;
  $("quick-sequence-start").value = preset?.sequence_start ?? "";
  const hasFbe = quickSheets.some(item => item.fbe);
  const incompatibleFbe = hasFbe && !sheet?.fbe_compatible;
  $("quick-sheet-note").textContent = !sheet ? "Choose a data source."
    : sheet.fbe_compatible ? "Reels FBE matches the expected topic, URL, sequence and prompt columns."
    : sheet.fbe || hasFbe ? "FBE mappings are available only for a compatible Reels FBE worksheet. Review or assign columns for this worksheet."
    : `${sheet.rows} physical rows. Review the suggested column assignments.`;
  const generating = $("quick-operation").value === "queue_video";
  $("quick-manual").querySelectorAll("[data-generate]").forEach(item => item.hidden = !generating);
  $("quick-manual").querySelectorAll("[data-existing]").forEach(item => item.hidden = generating);
  const roles = generating ? ["source_url", "prompt", "sequence", "label", "notebook_url"]
    : ["notebook_url", "sequence", "label", "title"];
  const extras = {video_url:"Existing video URL",location:"Video location",status:"Imported status",metadata:"Additional metadata"};
  roles.push(...Object.keys(extras));
  $("quick-mappings").replaceChildren(...roles.map(role => {
    const label = node("label", role === "notebook_url" && generating ? "Existing notebook URL (optional)" : quickRoles[role] || extras[role]);
    const select = node("select");
    select.name = role;
    if (extras[role]) select.dataset.metadata = "true";
    setOptions(select, [["", "Unassigned"], ...(sheet?.columns || []).map(col => [col.letter, col.header ? col.letter + " · " + col.header : col.letter])],
      extras[role] ? preset?.metadata?.[role] || sheet?.metadata?.[role] :
        preset ? preset.columns[role] : incompatibleFbe ? "" : sheet?.suggested[role]);
    label.append(select);
    return label;
  }));
  $("quick-concurrency").max = $("quick-size").value;
  $("quick-target").value = preset?.sequences ? "sequences" : preset?.row_target && preset.row_target !== "*" ? "rows" : "all";
  $("quick-target-value").value = preset?.sequences || (preset?.row_target !== "*" ? preset?.row_target : "") || "";
  drawQuickTarget();
  invalidateQuick();
}

function drawQuickTarget() {
  const target = $("quick-target").value;
  const required = target === "rows" || target === "sequences";
  $("quick-target-label").hidden = !required;
  $("quick-target-value").required = required;
  $("record-scope").value = target;
  $("record-scope-value").value = $("quick-target-value").value;
  $("record-scope-label").hidden = !required;
  $("quick-target-caption").textContent = target === "rows" ? "Physical rows, e.g. 2–11 or 2, 4, 9" : "Sequences, e.g. 02, 07, 10";
  $("record-scope-caption").textContent = $("quick-target-caption").textContent;
}

function readQuick() {
  const target = $("quick-target").value, value = $("quick-target-value").value.trim();
  return {
    source_id: Number($("quick-source").value), sheet: Number($("quick-sheet").value), operation: $("quick-operation").value,
    columns: Object.fromEntries([...$("quick-mappings").querySelectorAll("select:not([data-metadata])")].filter(input => input.value).map(input => [input.name, input.value])),
    generate_later: $("generate-later").checked,
    metadata: Object.fromEntries([...$("quick-mappings").querySelectorAll("[data-metadata]")].filter(input => input.value).map(input => [input.name,input.value])),
    row_target: target === "rows" ? value.replace(/[–—]/g, "-") : "*", sequences: target === "sequences" ? value : "",
    sequence_start: $("quick-sequence-start").value === "" ? null : Number($("quick-sequence-start").value),
    header: Number($("quick-header").value), start: Number($("quick-first").value),
    batch_size: Number($("quick-size").value), concurrency: Number($("quick-concurrency").value),
    output_dir: $("quick-output").value.trim(), filename_template: $("quick-filename").value.trim()
  };
}

function clearManualRows() {
  manualRows = [];
  $("quick-manual").reset();
  updateManualRows();
}

function updateManualRows() {
  $("quick-manual-count").textContent = manualRows.length + " records added";
  $("quick-manual-save").disabled = $("quick-manual-clear").disabled = !manualRows.length;
}

async function ingestQuickFile(file) {
  const path = workspacePath();
  const data = await uploadSource(file, path);
  if (path !== workspacePath()) return;
  await loadWorkspace();
  if (path === workspacePath()) await chooseQuickSource(data.id);
}

$("quick-create").onclick = () => {
  const form = $("quick-project-form");
  form.hidden = !form.hidden;
  if (!form.hidden) form.elements.name.focus();
};
$("quick-project-form").onsubmit = perform(async () => {
  const result = await api("projects", "POST", Object.fromEntries(new FormData($("quick-project-form"))));
  $("quick-project-form").reset();
  await switchProject(result.id);
});
$("quick-upload-form").onsubmit = perform(async () => {
  await ingestQuickFile($("quick-file").files[0]);
  $("quick-file").value = "";
});
$("quick-manual").onsubmit = perform(() => {
  const form = $("quick-manual"), values = new FormData(form);
  if (manualRows.length >= 100) throw new Error("Save this group before adding more than 100 manual records.");
  const required = $("quick-operation").value === "queue_video" ? ["Blog URL", "Generation prompt"] : ["Notebook URL"];
  if (required.some(key => !values.get(key).trim())) throw new Error("Enter the URL and any required prompt for this operation.");
  manualRows.push(quickManualFields.map(key => values.get(key)));
  form.reset();
  updateManualRows();
});
$("quick-manual-clear").onclick = clearManualRows;
$("quick-manual-save").onclick = perform(async () => {
  const csv = [quickManualFields, ...manualRows].map(values => values.map(value => '"' + value.replaceAll('"', '""') + '"').join(",")).join("\r\n");
  await ingestQuickFile(new File([csv], "Manual video records.csv", {type: "text/csv"}));
  clearManualRows();
});
$("quick-source").onchange = perform(() => chooseQuickSource($("quick-source").value));
$("quick-sheet").onchange = () => drawQuickWorksheet();
$("quick-operation").onchange = () => drawQuickWorksheet();
$("quick-target").onchange = drawQuickTarget;
$("quick-size").onchange = () => {
  const concurrency = $("quick-concurrency"), size = Number($("quick-size").value);
  concurrency.max = size;
  if (Number(concurrency.value) > size) concurrency.value = size;
};
$("quick-config").oninput = event => {
  if (event.target.id === "quick-target-value") drawQuickTarget();
  if (event.target.id === "quick-size") $("quick-size").onchange();
  invalidateQuick(false);
};
$("source-confirm").onchange = () => {
  $("quick-approval").checked = false;
  updateQuickStart();
};
$("quick-approval").onchange = updateQuickStart;
$("quick-builder").onclick = () => { draft(quickPlan.config); show("builder"); };
$("quick-start-recovery").onclick = () => {
  $("quick-preview").scrollIntoView({block: "center"});
  $("quick-preview").focus({preventScroll: true});
  $("quick-preview").click();
};
$("quick-start").onclick = perform(async () => {
  if ($("quick-start").disabled) return;
  const path = workspacePath();
  const revision = quickRevision;
  quickBusy = true;
  $("quick-start-error").hidden = true;
  $("quick-start-recovery").hidden = true;
  updateQuickStart();
  try {
    let result;
    try {
      result = await api(path + "quick/" + quickPlan.id + "/run", "POST", {
        rows: [...quickPicked].sort((a, b) => a - b), live_approval: $("quick-approval").checked,
        notebook_profile: quickPlan.notebook_profile, confirm_source: $("source-confirm").checked
      });
    } catch (error) {
      if (revision === quickRevision && path === workspacePath()) {
        readinessKey = "";
        $("quick-approval").checked = false;
        $("quick-start-error").textContent = error.message;
        $("quick-start-error").hidden = false;
        $("quick-start-recovery").hidden = !/refresh|already associated|preview/i.test(error.message);
      }
      return;
    }
    if (path !== workspacePath()) return;
    invalidateQuick();
    await refresh();
    for (const id of ["search", "workflow-filter", "status-filter", "first", "last"]) $(id).value = "";
    renderJobs();
    show("jobs");
    $("notice").textContent = "Started batch " + result.batch_id + "."
      + (result.groups.length > 1 ? " Start the " + (result.groups.length - 1) + " remaining batches manually in Jobs." : "");
  } finally {
    quickBusy = false;
    updateQuickStart();
  }
});
