"use strict";

let recordPage = null, recordRequest = 0, recordSearchTimer;
let renderedGroupKey = "";

function recordStatus(record) {
  if (record.external) return "Completed externally" + (record.job ? " / " + jobLabel(record.job.status) : "");
  if (!record.job) return {eligible: "Eligible", registered: "Registered", invalid: "Invalid"}[record.kind];
  return record.job.status === "blocked" ? "Blocked" : jobLabel(record.job.status);
}

function recordFinding(record) {
  const error = record.job?.error;
  const capacity = /capacity|maximum number of notebooks|notebook limit/i.test(error || "");
  return [record.findings.join(" "), capacity ? "The account has reached its Notebook capacity." : "", error]
    .filter(Boolean).join(" ");
}

function recordTick(record) {
  const tick = node("input");
  tick.type = "checkbox";
  tick.className = "record-select";
  tick.dataset.row = record.row;
  tick.checked = quickPicked.has(record.row);
  tick.disabled = record.kind !== "eligible";
  tick.setAttribute("aria-label", "Select physical row " + record.row);
  if (tick.disabled) tick.setAttribute("aria-description", recordFinding(record));
  tick.onchange = () => {
    if (tick.checked) quickPicked.add(record.row); else quickPicked.delete(record.row);
    selectionChanged();
  };
  const label = node("label");
  label.className = "record-toggle";
  label.append(tick);
  return label;
}

function recordBadge(record) {
  const badge = node("span", recordStatus(record));
  badge.className = "status-chip";
  badge.dataset.status = record.job?.status || record.kind;
  return badge;
}

function recordAction(record) {
  if (record.kind !== "eligible") return "—";
  if (quickPlan.quick.operation === "queue_download") return "Download completed video";
  return record.inputs.notebook_url ? "Use existing notebook" : "Create notebook and generate Short";
}

function recordPrompt(prompt) {
  if (!prompt) return null;
  const detail = node("details");
  detail.append(node("summary", "Show prompt"), node("pre", prompt));
  return detail;
}

function productionFields(record) {
  const job = record.job;
  return [["Account", job?.account], ["Generation", jobLabel(job?.video_status)],
    ["Download", jobLabel(job?.download_status)], ["Actual filename", job?.actual],
    ["Completed (UTC)", job?.downloaded_at]];
}

function recordValues(record) {
  const input = record.inputs, dl = node("dl");
  dl.className = "record-details";
  const entries = [
    ...productionFields(record),
    ...Object.entries(record.metadata || {}),
    ["Source URL", input.source_url && link(input.source_url, input.source_url)],
    ["Generation prompt", input.prompt && node("pre", input.prompt)],
    ["Notebook URL", (record.job?.notebook_url || input.notebook_url) && link(record.job?.notebook_url || input.notebook_url, record.job?.notebook_url || input.notebook_url)],
    ["Planned action", recordAction(record)],
    ["Expected filename", record.filename?.replace("{title}", "[video title]")],
    ["Validation", recordFinding(record) || "Ready"]
  ];
  for (const [label, value] of entries) if (value) {
    const dd = node("dd");
    if (value instanceof Node) dd.append(value); else dd.textContent = value;
    dl.append(node("dt", label), dd);
  }
  return dl;
}

function recordButtons(record) {
  const actions = node("div");
  actions.className = "record-actions";
  if (record.job) actions.append(button("Review job", () => openRecordDialog(record, false)));
  else if (record.kind !== "registered") actions.append(button("Edit", () => openRecordDialog(record, true)));
  return actions;
}

function renderRecordCard(record) {
  const card = node("article");
  card.className = "record-card";
  const title = node("div");
  title.className = "record-card-title";
  title.append(recordTick(record), node("strong", "Sequence " + (record.inputs.sequence || "—") + " · Row " + record.row),
    recordBadge(record));
  const detail = node("details");
  detail.append(node("summary", "Record details"), recordValues(record));
  card.append(title, node("h3", record.inputs.label || "Untitled record"),
    node("p", recordFinding(record) || (record.edited ? "Local changes saved" : "Ready")), detail, recordButtons(record));
  return card;
}

function drawRecordPage() {
  const data = recordPage;
  $("quick-rows").replaceChildren(...data.records.map(record => {
    const input = record.inputs;
    const details = recordPrompt(input.prompt) || node("span");
    if (record.metadata) {
      const extra = node("details");
      extra.append(node("summary","Imported metadata"));
      for (const [key,value] of Object.entries(record.metadata)) extra.append(node("p",key + " - " + value));
      details.append(extra);
    }
    return row(recordTick(record), record.row, input.sequence, input.label,
      input.source_url && link(input.source_url, input.source_url), details,
      (record.job?.notebook_url || input.notebook_url) && link(record.job?.notebook_url || input.notebook_url, record.job?.notebook_url || input.notebook_url), recordAction(record), recordBadge(record),
      recordFinding(record) || (record.edited ? "Ready · locally edited" : "Ready"),
      record.filename?.replace("{title}", "[video title]"), ...productionFields(record).map(([, value]) => value || null), recordButtons(record));
  }));
  $("record-cards").replaceChildren(...data.records.map(renderRecordCard));
  if (!data.records.length) {
    const empty = row("No records match these filters.");
    empty.firstElementChild.colSpan = 17;
    $("quick-rows").append(empty);
    $("record-cards").append(node("p", "No records match these filters."));
  }
  $("record-page").value = data.page;
  $("record-page").max = data.pages;
  $("record-page-total").textContent = "of " + data.pages;
  $("quick-prev").disabled = data.page === 1;
  $("quick-next").disabled = data.page === data.pages;
  updateRecordSummary();
}

function updateRecordSummary() {
  if (!quickPlan || !recordPage) return;
  const d = recordPage;
  $("quick-summary").textContent = `${quickPlan.source} / ${quickPlan.worksheet}. ${d.total} matching · ${d.records.length} visible · ${quickPicked.size} selected. `
    + `${d.totals.eligible} eligible · ${d.totals.invalid} invalid · ${d.totals.registered} registered · ${d.totals.blocked} blocked · ${d.totals.completed} completed.`
    + (quickPlan.missing_sequences.length ? " Sequences not found: " + quickPlan.missing_sequences.join(", ") : "")
    + (quickPlan.override_conflicts ? ` ${quickPlan.override_conflicts} local edits conflict with changed source rows.` : "");
  $("record-pick-page").disabled = !d.records.some(record => record.kind === "eligible" && !quickPicked.has(record.row));
  $("record-pick-all").disabled = d.eligible_rows.every(row => quickPicked.has(row));
  $("record-clear").disabled = !quickPicked.size;
  $("record-selection-help").textContent = quickPicked.size
    ? "Selection includes checked rows on other pages and rows hidden by search or status filters."
    : "";
}

function selectionChanged() {
  $("source-confirm").checked = false;
  $("quick-approval").checked = false;
  document.querySelectorAll(".record-select").forEach(tick => tick.checked = quickPicked.has(Number(tick.dataset.row)));
  updateRecordSummary();
  updateQuickStart();
}

function drawExecutionGroups() {
  const details = $("approval-details");
  details.replaceChildren();
  $("source-confirm-label").hidden = true;
  if (!quickPlan || !quickPicked.size) {
    $("record-execution").textContent = "Preview the worksheet and select eligible records to build the execution plan.";
    $("record-start-help").textContent = "";
    $("record-groups").hidden = true;
    return;
  }
  const size = quickPlan.config.batch_size, count = Math.ceil(quickPicked.size / size);
  $("record-execution").textContent = `${quickPicked.size} records · ${count} ${count === 1 ? "batch" : "batches"} · up to ${quickPlan.config.concurrency} concurrent jobs. `
    + `Output ${quickPlan.output_dir}. Filename ${quickPlan.filename_template}.`;
  const sequences = [...quickPicked].sort((a, b) => a - b).map(n => quickPlan.sequences_by_row[n]);
  const pattern = quickPlan.filename_template.replaceAll("{prefix}", quickPlan.project_prefix)
    .replaceAll("{title}", "[video title]");
  const status = workspaceMode() ? $("workspace-status").textContent : state.live ? quickPlan.verification_status : "Local demo";
  const summary = [
    ["Project", quickPlan.project_name + " (" + quickPlan.project_prefix + ")"],
    ["Spreadsheet", quickPlan.source], ["Worksheet", quickPlan.worksheet],
    ["Notebook account", workspaceMode() ? $("workspace-email").textContent || "Unverified workspace" : state.live ? (quickPlan.verified ? quickPlan.verified_account : "Verification required") : "Demo"],
    ["Connection", status], ["Execution readiness", workspaceMode() ? $("workspace-readiness").textContent : $("quick-policy").textContent], ["Sequences", sequences.join(", ")],
    ["Timing", quickPlan.quick.generate_later ? "Generate later only" : "Standard"], ["Batch size", size], ["Filename", pattern],
    ["Validation", quickPicked.size + " eligible selections. " + (recordPage?.totals.invalid || 0) + " invalid and " +
      (recordPage?.totals.registered || 0) + " registered records excluded."]
  ];
  for (const [name, value] of summary) details.append(node("dt", name), node("dd", value));
  if (state.live && quickPlan.other_projects.length) {
    $("source-confirm-label").hidden = false;
    $("source-confirm-text").textContent = "This spreadsheet is also saved in " + quickPlan.other_projects.join(", ") +
      ". I confirm these records belong in " + quickPlan.project_name + ". Otherwise switch projects and select or upload the correct source.";
  }
  const help = [];
  if (workspaceMode()) help.push($("quick-start").disabled ? $("quick-policy").textContent : "Ready to start batch.");
  else if (state.live && !quickPlan.verified) help.push("Verify the intended account in step 3, then preview again.");
  if (active()) help.push("Wait for the active batch to finish.");
  if (quickPlan.missing_sequences.length) help.push("Resolve the missing sequence numbers before starting.");
  if (!workspaceMode() && state?.live && !$("quick-approval").checked) help.push("Approve the checked records and Notebook account to start.");
  if (count > 1) help.push("Starting runs the first batch. Start the remaining approved batches from Jobs.");
  $("record-start-help").textContent = help.join(" ");
  $("record-groups").hidden = false;
  if (!$("record-groups").open) return;
  const ordered = [...quickPicked].sort((a, b) => a - b), key = size + ":" + ordered.join(",");
  if (key === renderedGroupKey) return;
  renderedGroupKey = key;
  const groups = [];
  for (let start = 0; start < ordered.length; start += size) {
    groups.push(node("li", "Worksheet rows " + ordered.slice(start, start + size).join(", ")));
  }
  $("record-group-list").replaceChildren(...groups);
}
$("record-groups").ontoggle = drawExecutionGroups;

async function loadRecordPage(page = 1) {
  if (!quickPlan) return;
  const plan = quickPlan, path = workspacePath(), request = ++recordRequest;
  const query = new URLSearchParams({
    page, sort: $("record-sort").value, size: $("record-size").value, search: $("record-search").value, status: $("record-status").value,
    eligible_only: $("quick-target").value === "eligible"
  });
  $("record-feedback").textContent = "Loading records…";
  $("record-list").setAttribute("aria-busy", "true");
  $("record-list").inert = true;
  for (const id of ["record-pick-page", "record-pick-all", "quick-prev", "quick-next"]) $(id).disabled = true;
  try {
    const result = await api(path + "quick/" + plan.id + "/records?" + query);
    if (plan !== quickPlan || request !== recordRequest) return;
    recordPage = result;
    const eligible = new Set(result.eligible_rows);
    for (const row of quickPicked) {
      if (!eligible.has(row)) {
        quickPicked.delete(row);
        $("quick-approval").checked = false;
      }
    }
    drawRecordPage();
    $("record-list").inert = false;
    $("record-list").setAttribute("data-ready", "");
    $("record-feedback").textContent = "";
    updateQuickStart();
  } catch (error) {
    if (plan === quickPlan && request === recordRequest) {
      $("record-feedback").textContent = error.message;
      $("record-list").removeAttribute("data-ready");
      $("quick-approval").checked = false;
      updateQuickStart();
    }
  } finally {
    if (request === recordRequest) $("record-list").removeAttribute("aria-busy");
  }
}

async function previewRecords(page = 1) {
  if ($("quick-sheet").value === "" || !$("quick-config").reportValidity()) return;
  invalidateQuick(false);
  const revision = quickRevision, path = workspacePath(), data = readQuick();
  const before = executionConnection()?.selection_revision;
  recordPage = null;
  $("quick-preview").disabled = true;
  $("record-selection-help").textContent = "";
  $("quick-summary").textContent = "Validating records…";
  try {
    const plan = await api(path + "quick/preview?paged=true", "POST", data);
    if (revision !== quickRevision || path !== workspacePath()) return;
    quickPlan = plan;
    $("quick-results").hidden = false;
    $("record-source-refresh").hidden = !state?.live || !sourceList.find(s => s.id === data.source_id)?.link;
    $("quick-details").textContent = JSON.stringify({config: plan.config, references: plan.references}, null, 2);
    await loadRecordPage(page);
    const account = executionConnection();
    if (plan === quickPlan && account?.verified && before !== account.selection_revision && !account.busy)
      refreshVerifiedPlan();
  } catch (error) {
    if (revision === quickRevision) $("quick-summary").textContent = error.message;
  } finally {
    if (revision === quickRevision) $("quick-preview").disabled = false;
  }
}

function openRecordDialog(record, editing) {
  const dialog = $("record-dialog"), title = $("record-dialog-title"), content = $("record-dialog-content");
  const plan = quickPlan;
  title.textContent = editing ? "Edit row " + record.row : "Review job " + record.job.id + " · Sequence " + record.job.sequence;
  content.replaceChildren();
  if (!editing) {
    content.append(recordBadge(record), recordValues(record));
    if (record.job.notebook_url) content.append(link("Open existing notebook", record.job.notebook_url));
    if (state.downloads.some(job => job.id === record.job.id)) {
      content.append(link("Download file", `/api/projects/${projectId}/downloads/${record.job.id}`, true));
    }
    content.append(node("p", "Jobs preserves the original Notebook profile and saved checkpoint."),
      button("Open job in Jobs", () => { dialog.close(); reviewJob(record.job.id, record.job.sequence); }));
    if (retryable.has(record.job.status) && !active()) {
      const action = record.job.status === "failed" ? "Select for retry in Jobs" : "Select for review in Jobs";
      content.append(button(action, () => {
        dialog.close();
        reviewJob(record.job.id, record.job.sequence, true);
      }));
    }
  } else {
    const form = node("form"), feedback = node("p"), originalInputs = new Map();
    feedback.setAttribute("role", "status");
    const fields = [["label", "Topic"], ["sequence", "Sequence"], ["notebook_url", "Existing notebook URL"]];
    if (plan.quick.operation === "queue_video") fields.push(["source_url", "Source URL"], ["prompt", "Generation prompt"]);
    for (const [key, labelText] of fields) {
      const label = node("label", labelText), input = node(key === "prompt" ? "textarea" : "input");
      input.name = key;
      const value = record.local_values?.[key] ?? record.values[key];
      input.value = value ?? "";
      originalInputs.set(key, {displayed: input.value, exact: value ?? ""});
      label.append(input);
      form.append(label);
      if (record.edited && String(record.values[key] ?? "") !== input.value) {
        const original = node("details");
        const imported = record.values[key] ?? "";
        original.append(node("summary", "Imported " + labelText), node("pre", imported),
          button("Restore imported " + labelText.toLowerCase(), () => {
            input.value = imported;
            originalInputs.set(key, {displayed: input.value, exact: imported});
            input.focus();
          }));
        form.append(original);
      }
    }
    const actions = node("div"), save = node("button", "Save local edits");
    actions.className = "toolbar";
    save.className = "primary";
    const send = async values => {
      if (quickPlan !== plan) { feedback.textContent = "Refresh the records before editing."; return; }
      for (const control of actions.querySelectorAll("button")) control.disabled = true;
      try {
        await api(workspacePath() + "quick/records/" + record.row, "PUT", {plan_id: plan.id, values});
        quickPicked.delete(record.row);
        dialog.close();
        await previewRecords(recordPage?.page);
      } catch (error) {
        feedback.textContent = error.message;
      } finally {
        for (const control of actions.querySelectorAll("button")) control.disabled = false;
      }
    };
    actions.append(save, button("Reset to source values", () => send({})), button("Cancel", () => dialog.close()));
    form.onsubmit = event => {
      event.preventDefault();
      const values = [...new FormData(form)].map(([key, value]) => {
        const original = originalInputs.get(key);
        return [key, value === original.displayed ? original.exact : value];
      });
      send(Object.fromEntries(values));
    };
    form.append(feedback, actions);
    content.append(form);
  }
  dialog.showModal();
}

$("quick-config").onsubmit = perform(() => previewRecords());
$("record-refresh").onclick = perform(() => previewRecords(recordPage?.page));
$("record-source-refresh").onclick = perform(async () => {
  if (quickBusy || sourceRefreshing) return;
  const plan = quickPlan, path = workspacePath(), control = $("record-source-refresh");
  sourceRefreshing = true;
  $("quick-approval").checked = false;
  updateQuickStart();
  control.disabled = true;
  $("record-feedback").textContent = "Reading the worksheet from Google Sheets…";
  try {
    const data = await api(path + `quick/source/${plan.quick.source_id}/${plan.quick.sheet}/refresh`, "POST");
    if (quickPlan !== plan) return;
    if (data.changed) quickPicked.clear();
    const selected = sourceList.find(s => s.id === plan.quick.source_id);
    if (selected) selected.sheets[plan.quick.sheet].refreshed_at = new Date().toISOString();
    $("snapshot-info").textContent = "Refreshed from Google Sheets. Changes saved locally.";
    await previewRecords(recordPage?.page);
    $("record-feedback").textContent = data.changed
      ? `${data.changed} physical rows changed. Rows: ${data.rows.join(", ")}${data.changed > data.rows.length ? " (first 100)" : ""}. Review again before approving.`
      : "Worksheet is current.";
  } catch (error) {
    if (plan === quickPlan) $("record-feedback").textContent = error.message;
  } finally {
    sourceRefreshing = false;
    control.disabled = false;
    refreshVerifiedPlan();
    updateQuickStart();
  }
});
$("record-scope").onchange = () => {
  $("quick-target").value = $("record-scope").value;
  drawQuickTarget();
  invalidateQuick(false);
};
$("record-scope-value").oninput = () => {
  $("quick-target-value").value = $("record-scope-value").value;
  invalidateQuick(false);
};
$("record-scope-value").onkeydown = event => {
  if (event.key === "Enter" && !$("quick-preview").disabled) $("quick-config").requestSubmit($("quick-preview"));
};
$("record-search").oninput = () => {
  clearTimeout(recordSearchTimer);
  recordSearchTimer = setTimeout(() => loadRecordPage(), 220);
};
for (const id of ["record-status", "record-size", "record-sort"]) $(id).onchange = () => loadRecordPage();
$("record-page").onchange = () => loadRecordPage(Math.max(1, Number($("record-page").value) || 1));
$("quick-prev").onclick = () => loadRecordPage(recordPage.page - 1);
$("quick-next").onclick = () => loadRecordPage(recordPage.page + 1);
$("record-pick-page").onclick = () => {
  recordPage.records.filter(record => record.kind === "eligible").forEach(record => quickPicked.add(record.row));
  selectionChanged();
};
$("record-pick-all").onclick = () => { recordPage.eligible_rows.forEach(row => quickPicked.add(row)); selectionChanged(); };
$("record-clear").onclick = () => { quickPicked.clear(); selectionChanged(); };
