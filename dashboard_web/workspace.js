"use strict";

let sourceList = [], savedList = [], registry, workspaceVersion = 0;
let sheetPage = 0, sortColumn = 0, reverseSort = false, sheetRequest = 0, sheetData;
let workflowKey, workflowVersion, draftPlan, planPage = 0, suggestions;
let targetCleared = false;
const workspacePath = () => "workspace/" + projectId + "/";
const form = $("workflow-form");
const sourceTypes = ["column", "cell", "range", "constant", "template", "combined", "sequence"];

function button(text, action) {
  const element = node("button", text);
  element.type = "button";
  element.onclick = action;
  return element;
}

function setOptions(select, entries, current) {
  select.replaceChildren(...entries.map(([key, name]) => {
    const opt = node("option", name);
    opt.value = key;
    return opt;
  }));
  if (entries.some(([key]) => String(key) === String(current))) select.value = current;
}

function sourceOptions(select) {
  setOptions(select, [["", "Choose a data source"], ...sourceList.map(s => [s.id, s.name + " · " + s.kind])], select.value);
}

function tabs(source, select, current) {
  const dataset = sourceList.find(s => s.id === Number(source));
  setOptions(select, (dataset?.sheets || []).map((sheet, i) => [i, sheet.name]), current);
  return dataset?.sheets[Number(select.value)];
}

async function loadWorkspace(reset = false) {
  const version = ++workspaceVersion, path = workspacePath();
  const [sources, saved, options] = await Promise.all([api(path + "sources"), api(path + "workflows"),
    registry || api("workspace/options")]);
  if (version !== workspaceVersion || path !== workspacePath()) return;
  sourceList = sources; savedList = saved; registry = options;
  renderSourceList();
  updateDefaultWorkflows(state?.projects.find(p => p.id === projectEdit));
  sourceOptions($("explore-source")); sourceOptions($("workflow-source"));
  setOptions($("saved-workflows"), [["", "Choose a saved workflow"], ...savedList.map(w =>
    [w.workflow, w.config.name + " · v" + w.version])], workflowKey);
  setOptions($("starter-template"), registry.templates.map((template, index) => [index, template.name]), $("starter-template").value);
  if (reset) {
    $("upload-results").replaceChildren();
    syncProjectGoogle(state?.projects.find(p => p.id === projectId));
    sourceGoogle.reset("");
    quickGoogle.reset("");
    $("assistant-text").value = ""; $("assistant-text").oninput();
    draft();
    await selectDataset();
  }
  if (path === workspacePath()) await loadQuickSources(reset);
}

async function uploadSource(file, path) {
  if (file.size > 5000000) throw new Error("File exceeds 5 MB.");
  const response = await fetch("/api/" + path + "uploads", {
    method: "POST", headers: {"X-ContentFlow": "dashboard", "X-Filename": encodeURIComponent(file.name)}, body: file
  });
  const data = await response.json();
  if (!response.ok) throw new Error(data.detail === "Not Found" ? "Upload endpoint unavailable. Restart ContentFlow and reload." : data.detail);
  return data;
}

async function uploadFiles(files) {
  if (!files.length) return;
  const path = workspacePath(), results = $("upload-results");
  results.replaceChildren();
  for (const file of files) {
    if (path !== workspacePath()) return;
    const item = node("li", file.name + " · uploading");
    results.append(item);
    try {
      const data = await uploadSource(file, path);
      item.textContent = file.name + (data.duplicate ? " · already uploaded" : " · ready to explore");
    } catch (error) {
      item.textContent = file.name + " · " + error.message;
    }
  }
  if (path === workspacePath()) { $("upload-files").value = ""; await loadWorkspace(); }
}

$("upload-form").onsubmit = perform(async () => uploadFiles([...$("upload-files").files]));
$("quick-upload").onclick = () => { show("sources"); $("upload-files").click(); };
const drop = $("drop-files");
drop.ondragover = event => { event.preventDefault(); drop.classList.add("dragging"); };
drop.ondragleave = () => drop.classList.remove("dragging");
drop.ondrop = perform(async event => {
  drop.classList.remove("dragging"); await uploadFiles([...event.dataTransfer.files]);
});
async function selectDataset() {
  tabs($("explore-source").value, $("explore-sheet"), 0);
  await selectSheet();
}

async function selectSheet() {
  const settings = tabs($("explore-source").value, $("explore-sheet"), $("explore-sheet").value);
  $("explore-header").value = settings?.header ?? 0;
  $("explore-start").value = settings?.start ?? 1;
  $("explore-search").value = "";
  $("explore-target").value = "*";
  targetCleared = false; sheetPage = 0; sortColumn = 0; reverseSort = false;
  await renderSheet();
}

async function renderSheet() {
  const request = ++sheetRequest;
  const source = $("explore-source").value;
  if (!source || !$("explore-sheet").value) {
    sheetData = null;
    $("explore-status").textContent = "Choose an uploaded or connected source.";
    $("sheet-header").replaceChildren(); $("sheet-rows").replaceChildren(); $("column-profile").textContent = "";
    for (const id of ["sheet-prev", "sheet-next", "to-builder", "select-filtered"]) $(id).disabled = true;
    return;
  }
  $("explore-status").textContent = "Loading worksheet…";
  const query = new URLSearchParams({target: targetCleared ? "none" : $("explore-target").value || "*",
    search: $("explore-search").value, sort: sortColumn, reverse: reverseSort, page: sheetPage,
    header: $("explore-header").value, start: $("explore-start").value});
  const data = await api(workspacePath() + "sources/" + source + "/" + $("explore-sheet").value + "?" + query);
  if (request !== sheetRequest) return;
  sheetData = data;
  renderGrid(data);
}

function chooseTarget(expression, event) {
  const target = $("explore-target");
  target.value = event.shiftKey && target.value && target.value !== "*" ? target.value + ", " + expression : expression;
  targetCleared = false;
  return renderSheet();
}

function renderGrid(data) {
  const head = node("tr"), selected = data.selected;
  head.append(node("th", "Row"));
  for (const [i, column] of data.columns.entries()) {
    const th = node("th");
    const choose = button(column.letter + (column.label ? " · " + column.label : ""),
      perform(event => chooseTarget(column.letter, event)));
    const sort = button(sortColumn === i + 1 && reverseSort ? "↓" : "↑", perform(async () => {
      reverseSort = sortColumn === i + 1 && !reverseSort; sortColumn = i + 1; sheetPage = 0;
      await renderSheet();
    }));
    sort.setAttribute("aria-label", "Sort by column " + column.letter);
    th.append(choose, sort); head.append(th);
  }
  $("sheet-header").replaceChildren(head);
  $("sheet-rows").replaceChildren(...data.rows.map(record => {
    const tr = node("tr");
    const heading = node("th"); heading.scope = "row";
    heading.append(button(record.row, perform(event => chooseTarget(String(record.row), event)))); tr.append(heading);
    for (const [i, column] of data.columns.entries()) {
      const td = node("td"), ref = column.letter + record.row;
      const metadata = record.details[column.letter];
      const isSelected = record.selected.includes(i + 1);
      if (isSelected) td.dataset.selected = "true";
      const value = record.values[i] ?? (metadata?.missing_cache ? "Formula has no cached value" : "");
      const control = button(String(value) || "—", perform(event => chooseTarget(ref, event)));
      control.setAttribute("aria-label", ref + ": " + value);
      control.setAttribute("aria-pressed", String(isSelected));
      if (metadata) control.title = [metadata.formula, metadata.hyperlink].filter(Boolean).join("\n");
      td.append(control); tr.append(td);
    }
    return tr;
  }));
  const summary = data.summary;
  $("column-profile").textContent = JSON.stringify(summary.columns || [], null, 2);
  $("explore-status").textContent = [
    data.total + " matching rows", selected.rows + " selected rows", selected.columns + " selected columns",
    selected.cells + " selected cells", summary.rows + " physical rows in imported range",
    summary.populated_records + " populated records", summary.blank_rows + " empty rows",
    summary.header_or_skipped_rows + " populated header or skipped rows",
    "header candidates " + (data.candidates.join(", ") || "none"), "page " + (sheetPage + 1)
  ].join(" · ");
  $("worksheet-table").setAttribute("aria-label", "Worksheet " + data.sheet);
  $("sheet-prev").disabled = sheetPage === 0;
  $("sheet-next").disabled = (sheetPage + 1) * 50 >= data.total;
  $("to-builder").disabled = !selected.cells;
  $("select-filtered").disabled = !data.rows.length;
}

$("explore-source").onchange = perform(selectDataset);
$("explore-sheet").onchange = perform(selectSheet);
$("explore-header").onchange = perform(async () => {
  if (Number($("explore-start").value) <= Number($("explore-header").value)) {
    $("explore-start").value = Number($("explore-header").value) + 1;
  }
  await renderSheet();
});
$("explore-start").onchange = perform(renderSheet);
$("explore-search").onchange = perform(async () => { sheetPage = 0; await renderSheet(); });
$("explore-form").onsubmit = perform(async () => { targetCleared = false; await renderSheet(); });
$("clear-target").onclick = perform(async () => { targetCleared = true; $("explore-target").value = ""; await renderSheet(); });
$("select-filtered").onclick = perform(async () => {
  const query = new URLSearchParams({search: $("explore-search").value});
  const path = workspacePath(), source = $("explore-source").value, sheet = $("explore-sheet").value;
  const result = await api(path + "matches/" + source + "/" + sheet + "?" + query);
  if (path !== workspacePath() || source !== $("explore-source").value || sheet !== $("explore-sheet").value) return;
  await chooseTarget(result.target, {});
});
$("sheet-prev").onclick = perform(async () => { sheetPage--; await renderSheet(); });
$("sheet-next").onclick = perform(async () => { sheetPage++; await renderSheet(); });
$("to-builder").onclick = () => {
  $("workflow-source").value = $("explore-source").value;
  tabs($("workflow-source").value, $("workflow-sheet"), $("explore-sheet").value);
  form.elements.header.value = $("explore-header").value;
  form.elements.start.value = $("explore-start").value;
  form.elements.target.value = $("explore-target").value || "*";
  invalidatePlan(); show("builder");
};

function readRows(id) {
  return [...$(id).children].map(entry => Object.fromEntries([...entry.querySelectorAll("[data-key]")]
    .map(control => [control.dataset.key, control.type === "checkbox" ? control.checked : control.value])));
}

function editor(container, controls, data) {
  const card = node("div"); card.className = "editor-row";
  const grid = node("div"); grid.className = "grid";
  for (const [key, labelText, type, choices] of controls) {
    const label = node("label", labelText);
    const control = node(type === "select" ? "select" : "input");
    if (type === "select") setOptions(control, choices.map(choice => Array.isArray(choice) ? choice : [choice, choice]), data[key]);
    else { control.type = type; control.value = data[key] ?? ""; control.checked = data[key] === true; }
    control.dataset.key = key;
    if (key === "id") control.readOnly = true;
    label.append(control); grid.append(label);
  }
  const bar = node("div"); bar.className = "toolbar";
  bar.append(button("Move up", () => {
    if (card.previousElementSibling) card.previousElementSibling.before(card);
    refreshBindings(); invalidatePlan();
  }), button("Move down", () => {
    if (card.nextElementSibling) card.before(card.nextElementSibling);
    refreshBindings(); invalidatePlan();
  }), button("Remove", () => {
    card.remove(); refreshBindings(); invalidatePlan();
  }));
  card.append(grid, bar);
  $(container).append(card);
}

function field(data = {}) {
  editor("custom-fields", [
    ["id", "Stable field ID", "text"], ["name", "Display name", "text"], ["enabled", "Enabled", "checkbox"],
    ["type", "Source type", "select", sourceTypes], ["source", "Column, cell, value or expression", "text"],
    ["default", "Default value", "text"], ["role", "Role", "select", ["input", "output", "metadata"]],
    ["validation", "Validation", "select", [["", "None"], ["required", "Required"], ["url", "URL"], ["number", "Number"]]]
  ], {id: "f" + crypto.randomUUID().replaceAll("-", ""), name: "", enabled: true, type: "column", ...data});
}

function condition(data = {}) {
  editor("conditions", [["field", "Field ID or column letter", "text"],
    ["operator", "Operator", "select", registry.operators], ["value", "Value", "text"], ["end", "Upper bound", "text"]], data);
}

function action(data = {}) {
  editor("workflow-actions", [["action", "Supported action", "select",
    Object.entries(registry.actions).map(([id, spec]) => [id, spec.label])], ["enabled", "Enabled", "checkbox"]],
    {enabled: true, ...data});
}

function refreshBindings(values) {
  const root = $("bindings");
  values ||= Object.fromEntries([...root.querySelectorAll("select")].map(s => [s.name, s.value]));
  const fields = readRows("custom-fields").filter(item => item.enabled);
  const queue = readRows("workflow-actions").find(step => step.enabled && step.action.startsWith("queue_"));
  const bindings = queue ? [...registry.actions[queue.action].inputs, "label",
    ...(queue.action === "queue_download" ? ["title"] : [])] : [];
  root.replaceChildren(...bindings.map(key => {
    const label = node("label", "Bind " + key.replaceAll("_", " "));
    const select = node("select"); select.name = key;
    setOptions(select, [["", "Choose a field"], ...fields.map(item => [item.id, item.name || item.id])], values[key]);
    label.append(select); return label;
  }));
}

function invalidatePlan() {
  draftPlan = null;
  $("plan-preview").hidden = true;
  $("export-plan").hidden = true;
}

function draft(config = {}, key, version) {
  form.reset(); workflowKey = key; workflowVersion = version;
  $("saved-workflows").value = key ?? "";
  for (const id of ["custom-fields", "conditions", "workflow-actions", "bindings"]) $(id).replaceChildren();
  fill(form, config);
  const defaults = tabs($("workflow-source").value, $("workflow-sheet"), config.sheet);
  for (const k of ["header", "start"]) form.elements[k].value = config[k] ?? defaults?.[k] ?? (k === "header" ? 0 : 1);
  (config.fields || []).forEach(field);
  (config.conditions || []).forEach(condition);
  (config.actions || []).forEach(action);
  refreshBindings(config.bindings || {});
  invalidatePlan();
}

function definition() {
  if (!form.reportValidity()) return null;
  const data = Object.fromEntries(new FormData(form));
  delete data[""];
  for (const select of $("bindings").querySelectorAll("select")) delete data[select.name];
  for (const key of ["source_id", "sheet", "header", "start", "batch_size", "concurrency"]) data[key] = Number(data[key]);
  return {...data, fields: readRows("custom-fields"), conditions: readRows("conditions"),
    actions: readRows("workflow-actions"),
    bindings: Object.fromEntries([...$("bindings").querySelectorAll("select")].filter(s => s.value).map(s => [s.name, s.value]))};
}

function applyStarter(starter, target) {
  const source = $("workflow-source").value || $("explore-source").value || sourceList[0]?.id;
  draft({name: starter.name || "Suggested workflow", source_id: source, sheet: $("workflow-sheet").value || 0,
    target: target || form.elements.target.value || "*", header: Number(form.elements.header.value),
    start: Number(form.elements.start.value), fields: Object.entries(starter.columns).map(([id, column]) =>
      ({id, name: id.replaceAll("_", " "), type: "column", source: column, enabled: true})),
    actions: starter.action ? [{action: starter.action, enabled: true}] : [],
    bindings: Object.fromEntries(Object.keys(starter.columns).map(id => [id, id]))});
}

$("workflow-source").onchange = $("workflow-sheet").onchange = () => {
  const sheet = tabs($("workflow-source").value, $("workflow-sheet"), $("workflow-sheet").value);
  if (sheet) { form.elements.header.value = sheet.header; form.elements.start.value = sheet.start; }
};
form.oninput = invalidatePlan;
form.onchange = event => {
  if (event.target.closest("#custom-fields, #workflow-actions")) refreshBindings();
};
$("add-field").onclick = () => { field(); refreshBindings(); invalidatePlan(); };
$("add-condition").onclick = () => { condition(); invalidatePlan(); };
$("add-action").onclick = () => { action(); refreshBindings(); invalidatePlan(); };
$("new-workflow").onclick = () => draft();
$("duplicate-workflow").onclick = () => {
  const data = definition(); if (data) draft({...data, name: (data.name + " copy").slice(0, 100)});
};
$("load-workflow").onclick = () => {
  const saved = savedList.find(item => item.workflow === $("saved-workflows").value);
  if (saved) draft(saved.config, saved.workflow, saved.version);
};
$("apply-template").onclick = perform(async () => {
  const template = registry.templates[Number($("starter-template").value)];
  if (!template.worksheet) { applyStarter(template); return; }
  const source = $("workflow-source").value || $("explore-source").value || sourceList[0]?.id;
  if (!source) throw new Error("Choose the FBE workbook before applying its template.");
  const path = workspacePath();
  const {worksheets, recommended} = await api(path + "quick/source/" + source);
  if (path !== workspacePath()) return;
  const sheet = worksheets[recommended];
  if (!sheet?.fbe_compatible) throw new Error("No compatible Reels FBE worksheet found. Choose the correct workbook or map its fields manually.");
  const columns = {...template.columns};
  if (sheet.suggested.notebook_url !== columns.notebook_url) delete columns.notebook_url;
  draft({name: template.name, source_id: source, sheet: recommended, header: sheet.header, start: sheet.start,
    fields: Object.entries(columns).map(([id, column]) => ({id, name: id.replaceAll("_", " "), type: "column", source: column})),
    actions: [{action: template.action}], bindings: Object.fromEntries(Object.keys(columns).map(id => [id, id]))});
  $("notice").textContent = "Reels FBE selected. Review the editable field assignments before previewing.";
});
$("save-workflow").onclick = perform(async () => {
  const data = definition(), path = workspacePath(); if (!data) return;
  const saved = await api(path + "workflow" + (workflowKey ? "?workflow=" + workflowKey : ""), "POST", data);
  if (path !== workspacePath()) return;
  workflowKey = saved.workflow; workflowVersion = saved.version;
  invalidatePlan(); await loadWorkspace(); await refresh();
  $("notice").textContent = "Saved workflow version " + saved.version + ".";
});
form.onsubmit = perform(async () => {
  const data = definition(), path = workspacePath(); if (!data) return;
  const query = workflowKey ? "?" + new URLSearchParams({workflow: workflowKey, version: workflowVersion}) : "";
  const result = await api(path + "plan" + query, "POST", data);
  if (path !== workspacePath() || JSON.stringify(data) !== JSON.stringify(definition())) return;
  draftPlan = result; planPage = 0;
  $("plan-preview").hidden = false; $("export-plan").hidden = true; renderPlan();
});
function renderPlan() {
  const plan = draftPlan, rows = [...plan.included, ...plan.invalid].sort((a, b) => a.row - b.row);
  $("plan-summary").textContent = plan.included.length + " included · " + plan.excluded + " excluded · " + plan.invalid.length + " invalid";
  $("plan-settings").textContent = [
    plan.project + " / " + plan.config.name + (plan.version ? " v" + plan.version : " · draft"),
    plan.source + " / " + plan.worksheet + " / " + plan.config.target,
    "Batch " + plan.config.batch_size + " · concurrency " + plan.config.concurrency,
    "Output " + plan.output_dir + " / " + plan.filename_template,
    ...plan.actions.map(id => registry.actions[id].label + " · " + registry.actions[id].permission),
    "External write-back disabled",
    ...(plan.actions.includes("audit") ? ["Audit findings " + JSON.stringify(plan.audit)] : []),
    "Field references " + JSON.stringify(plan.references),
    "Conditions " + plan.config.group + " " + JSON.stringify(plan.config.conditions)
  ].join("\n");
  $("plan-rows").replaceChildren(...rows.slice(planPage * 50, (planPage + 1) * 50).map(entry => row(entry.row,
    node("pre", JSON.stringify(entry.inputs, null, 2)), node("pre", JSON.stringify(entry.values, null, 2)),
    entry.findings.join(" "))));
  $("plan-prev").disabled = planPage === 0; $("plan-next").disabled = (planPage + 1) * 50 >= rows.length;
  $("approve-plan").disabled = plan.actions.some(id => id.startsWith("queue_")) && (workspaceMode() || plan.invalid.length > 0 || !plan.included.length);
}
$("plan-prev").onclick = () => { planPage--; renderPlan(); };
$("plan-next").onclick = () => { planPage++; renderPlan(); };
$("approve-plan").onclick = perform(async () => {
  const plan = draftPlan, path = workspacePath();
  if (!plan) return;
  const liveQueue = state.live && plan.actions.some(a => a.startsWith("queue_"));
  if (liveQueue && workspaceMode()) throw new Error("Use Quick Start to approve a workspace batch.");
  if (liveQueue && !plan.verified) throw new Error("Verify the Notebook account and preview this workflow again.");
  const warning = liveQueue && plan.other_projects.length ? " Also saved in " + plan.other_projects.join(", ") + ". Confirm source ownership." : "";
  if (!confirm(liveQueue ? "Queue " + plan.source + " / " + plan.worksheet + " in " + plan.project_name +
    " for " + plan.verified_account + " at " + plan.output_dir + "?" + warning : "Approve this local plan and queue its jobs if applicable?")) return;
  const result = await api(path + "plan/" + plan.id + "/approve?confirm_source=" + Boolean(warning), "POST");
  if (path !== workspacePath() || plan !== draftPlan) return;
  $("notice").textContent = result.audited != null ? result.audited + " rows audited." :
    result.inserted + " jobs added · " + result.duplicates + " already present.";
  $("export-plan").href = "/api/" + path + "plan/" + plan.id + "/report";
  $("export-plan").hidden = false;
  $("approve-plan").disabled = true; await refresh();
});
$("export-workflow").onclick = () => {
  const data = definition(); if (!data) return;
  const url = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], {type: "application/json"}));
  const download = node("a"); download.href = url; download.download = "contentflow-workflow.json";
  download.click(); setTimeout(() => URL.revokeObjectURL(url), 1000);
};
$("import-workflow").onchange = perform(async () => {
  const file = $("import-workflow").files[0];
  if (!file || file.size > 250000) throw new Error("Choose a workflow JSON file up to 250 KB.");
  const data = JSON.parse(await file.text());
  // The API validates imported definitions before they can be saved, previewed or executed.
  if (!data || typeof data.name !== "string" || !Array.isArray(data.fields) || !Array.isArray(data.actions)) {
    throw new Error("Invalid workflow JSON.");
  }
  draft(data);
  $("notice").textContent = "Workflow imported as a draft. Choose its project data source and validate.";
});
$("assistant-text").oninput = () => {
  suggestions = null; $("use-suggestions").disabled = true; $("assistant-result").textContent = "";
};
$("assistant-form").onsubmit = perform(async () => {
  const text = $("assistant-text").value;
  const result = await api("workspace/suggest", "POST", {text});
  if (text !== $("assistant-text").value) return;
  suggestions = result;
  $("assistant-result").textContent = JSON.stringify(suggestions, null, 2);
  $("use-suggestions").disabled = false;
});
$("use-suggestions").onclick = () => {
  if (!confirm("Replace the current draft with the rule-based suggestions?")) return;
  applyStarter(suggestions, suggestions.target);
  form.elements.instructions.value = $("assistant-text").value;
  show("builder");
};

const connectionLabels = {
  unavailable: "Demo mode · Google Sheets access is off", not_configured: "First-time setup required",
  authorization_required: "Authorization required", authorizing: "Waiting for Google sign-in",
  connected: "Connected", refresh_required: "Access token expired · refreshes on next read",
  expired: "Authorization expired or revoked", configuration_error: "Google credential storage unavailable"
};

function updateDefaultWorkflows(project) {
  const select = $("project-form").elements.default_workflow;
  const ids = project?.id === projectId ? savedList : [];
  setOptions(select, [["", "No default workflow"], ...ids.map(w => [w.workflow, w.config.name])],
    project?.default_workflow ?? "");
}

function syncProjectGoogle(project) {
  projectGoogle.reset(project?.spreadsheet || "", project?.worksheet || "");
}

async function openImported(source, index, builder) {
  $("explore-source").value = source;
  tabs(source, $("explore-sheet"), index);
  await selectSheet();
  if (builder) {
    const key = state?.projects.find(p => p.id === projectId)?.default_workflow;
    const saved = savedList.find(w => w.workflow === key);
    if (saved) {
      draft(saved.config, saved.workflow, saved.version);
      if (saved.config.source_id === source && saved.config.sheet === index) {
        show("builder");
        return;
      }
    }
    $("to-builder").click();
  } else show("explorer");
}

function worksheetCounts(summary) {
  return summary.rows + " physical rows · " + summary.populated_records + " populated records · " +
    summary.blank_rows + " empty rows" + (summary.grid_rows ? " · " + summary.grid_rows + " allocated Google rows" : "");
}

function renderSourceList() {
  $("source-rows").replaceChildren(...sourceList.map(source => {
    const sheetList = node("details");
    sheetList.append(node("summary", source.sheets.length + (source.sheets.length === 1 ? " worksheet" : " worksheets")));
    const entries = node("ul");
    source.sheets.forEach((sheet, index) => {
      const item = node("li");
      item.append(node("strong", sheet.name), node("p", worksheetCounts(sheet.summary)),
        button("Explore worksheet", perform(() => openImported(source.id, index, false))));
      entries.append(item);
    });
    sheetList.append(entries);
    const actions = node("div");
    actions.className = "source-actions";
    actions.append(button("Explore", perform(() => openImported(source.id, 0, false))));
    if (source.link) actions.append(button("Manage Sheets", () => {
      sourceGoogle.reset(source.link, "", source);
      show("sources");
      sourceGoogle.url.focus();
    }));
    const status = source.kind === "Google Sheets" ? source.refreshed_at ?
      "Imported · " + source.refreshed_at + " UTC" : "Imported snapshot · refresh available" : "Local upload";
    const filename = node("span", source.name);
    filename.className = "source-filename"; filename.title = source.name;
    return row(filename, node("span", source.kind + " · " + status), sheetList, actions);
  }));
  if (!sourceList.length) $("source-rows").append(row("No sources for this project yet."));
}

function googlePanel(id, useForProject, onImport) {
  const root = $(id);
  root.append($("google-panel-template").content.cloneNode(true));
  const control = key => root.querySelector('[data-google="' + key + '"]');
  let publicTab = false;
  let connection = {}, discovered = null, imported = null, preferred = "", sequence = 0;
  const spreadsheetBase = value => value.split(/[?#]/)[0].replace(/\/(?:edit\/?)?$/, "");
  for (const [hint, controls] of Object.entries({
    "account-help": ["connect", "switch", "test", "disconnect", "cancel"], "setup-help": ["client-save"],
    "sheet-help": ["discover", "tabs", "preview", "import", "refresh", "explore", "builder"]
  })) {
    control(hint).id = id + "-" + hint;
    controls.forEach(key => control(key).setAttribute("aria-describedby", control(hint).id));
  }

  function checked() {
    return [...control("tabs-list").querySelectorAll("input:checked")].map(element => Number(element.value));
  }

  function draw() {
    const status = connection.state;
    const ready = ["connected", "refresh_required"].includes(status) && connection.read;
    const waiting = status === "authorizing";
    const working = state && active();
    const demo = status === "unavailable";
    const problem = status === "configuration_error";
    const hasUrl = Boolean(control("url").value.trim());
    const hasImport = Boolean(imported?.worksheets?.length);
    const refreshable = imported?.worksheets?.some(sheet => sheet.gid != null);
    const setup = control("setup");
    control("status").textContent = [connectionLabels[status], connection.account || (ready ? "Authorized account · email unavailable" : ""),
      ready ? "Read-only Sheets access" : "",
      connection.message].filter(Boolean).join(" · ");
    setup.hidden = !status || demo || problem || connection.configured;
    if (!demo) control("live-help").hidden = true;
    control("client-save").disabled = !control("client-file").files.length || waiting || Boolean(connection.can_disconnect);
    control("setup-help").textContent = waiting ? "Finish or cancel sign-in before changing the OAuth client."
      : connection.can_disconnect ? "Disconnect the account before changing the OAuth client."
      : !control("client-file").files.length ? "Choose the downloaded Desktop app JSON to enable Save OAuth client."
      : "The client configuration is encrypted for this Windows account.";
    control("connect").hidden = ready;
    control("connect").textContent = status === "expired" ? "Reconnect Google Sheets" : "Continue with Google";
    control("connect").disabled = waiting || Boolean(working);
    control("switch").hidden = !ready;
    control("switch").disabled = Boolean(working);
    control("test").disabled = !ready;
    control("cancel").hidden = !waiting;
    control("disconnect").disabled = !connection.can_disconnect || waiting || Boolean(working);
    control("account-help").textContent = waiting ? "Finish Google Sheets sign-in or cancel here. A 403 affects Sheets only. Use Switch Google Account in step 3 for Gemini Notebook."
      : working ? "Account changes are paused until the active batch closes."
      : demo ? "Select Continue with Google for the live-mode restart command."
      : problem ? "Use the Windows account that saved these credentials."
      : !connection.configured ? "Use Continue with Google to open Advanced Settings for first-time setup."
      : status === "expired" ? "Reconnect Google Sheets to grant access again."
      : status === "refresh_required" ? "Discover or refresh a worksheet to renew access automatically. Reconnect can switch accounts."
      : !connection.can_disconnect ? "Continue with Google to grant read-only Sheets access."
      : "Switch accounts explicitly or disconnect to revoke Sheets access. Notebook browser sessions are managed separately.";
    const projectReady = !useForProject || projectEdit === projectId;
    const available = !demo && projectReady && hasUrl;
    control("discover").disabled = !available;
    control("tabs").disabled = !available || !discovered;
    control("preview").disabled = control("import").disabled = !available || !discovered || !checked().length;
    control("refresh").disabled = !available || !refreshable;
    control("explore").disabled = control("builder").disabled = !hasImport;
    const next = !ready ? "Validate a public worksheet URL or connect for private access."
      : !projectReady ? "Save this project before reading a spreadsheet."
      : !hasUrl ? "Paste a Google Sheets sharing URL to enable discovery."
      : !discovered ? "Discover worksheets to enable selection, preview and import."
      : !checked().length ? "Select at least one worksheet to enable preview and import." : "";
    control("sheet-help").textContent = [
      next, !hasImport ? "Import a worksheet to enable Refresh and open it in the workspace."
        : !refreshable ? "Discover and re-import this spreadsheet to enable refresh." : ""
    ].filter(Boolean).join(" ");
    control("import").textContent = useForProject ? "Save & Import" : "Import selected worksheets";
  }

  function reset(url, preferredName = "", source = null) {
    sequence++;
    control("url").value = url; preferred = preferredName; discovered = null; publicTab = false;
    if (!source && url) {
      source = sourceList.find(item => item.link && spreadsheetBase(item.link) === spreadsheetBase(url));
    }
    imported = source ? {id: source.id, worksheets: source.sheets.map((sheet, index) => ({...sheet, index}))} : null;
    publicTab = Boolean(source?.sheets.length === 1 && source.sheets[0].public);
    control("tabs-list").replaceChildren(); control("preview-data").replaceChildren();
    control("sheet-status").textContent = imported ? "Data imported · refresh to retrieve changes." :
      useForProject && projectEdit !== projectId ? "Save this project before importing worksheets." : "";
    draw();
  }

  function operate(action) {
    return async event => {
      event.preventDefault();
      try {
        await action();
      } catch (error) {
        control("sheet-status").textContent = error.message;
        await refreshGoogle().catch(() => {});
      }
    };
  }

  control("url").oninput = () => reset(control("url").value);
  control("client-file").onchange = draw;
  control("client-save").onclick = operate(async () => {
    const file = control("client-file").files[0];
    if (!file || file.size > 16000) throw new Error("Choose a Desktop OAuth JSON file up to 16 KB.");
    await api("google/client", "PUT", {document: await file.text()});
    control("client-file").value = "";
    control("setup").open = false;
    await refreshGoogle();
    control("connect").focus();
  });
  control("connect").onclick = operate(async () => {
    await refreshGoogle();
    if (connection.state === "unavailable") {
      control("live-help").hidden = false;
      control("live-help").focus();
      return;
    }
    if (connection.state === "configuration_error" || connection.state === "authorizing") return;
    if (!connection.configured) {
      control("setup").open = true;
      control("setup").querySelector("summary").focus();
      return;
    }
    await api("google/connect", "POST", {identify: control("identify").checked});
    control("sheet-status").textContent = "";
    await refreshGoogle();
  });
  control("switch").onclick = operate(async () => {
    if (!confirm("Choose a different Google account for Sheets? The current connection stays active until new consent succeeds.")) return;
    await api("google/connect", "POST", {replace: true});
    control("sheet-status").textContent = "";
    await refreshGoogle();
  });
  control("cancel").onclick = operate(async () => {
    await api("google/cancel", "POST"); await refreshGoogle();
  });
  control("test").onclick = operate(async () => {
    await api("google/test", "POST");
    await refreshGoogle();
    control("sheet-status").textContent = "Sheets authorization is ready. Discover worksheets to verify access to a specific spreadsheet.";
  });
  control("disconnect").onclick = operate(async () => {
    if (!confirm("Disconnect Sheets and revoke ContentFlow’s spreadsheet authorization? Imported worksheets remain available locally.")) return;
    await api("google/disconnect", "POST");
    await refreshGoogle();
  });
  control("sheet-form").onsubmit = operate(async () => {
    const version = ++sequence, path = workspacePath(), url = control("url").value;
    control("sheet-status").textContent = "Checking spreadsheet access…";
    const data = await api(path + "google/discover", "POST", {url, public: true});
    if (version !== sequence || path !== workspacePath()) return;
    discovered = url;
    publicTab = Boolean(data.public);
    const preferredSheet = data.worksheets.find(item => item.sheetId === data.gid) ||
      data.worksheets.find(item => item.title === preferred) ||
      data.worksheets.find(item => item.title.trim().toLowerCase() === "reels fbe") || data.worksheets[0];
    control("tabs-list").replaceChildren(...data.worksheets.map(sheet => {
      const label = node("label"); label.className = "check-label";
      const box = node("input"); box.type = "checkbox"; box.value = sheet.sheetId;
      box.checked = sheet === preferredSheet;
      box.onchange = draw;
      label.append(box, document.createTextNode(sheet.title)); return label;
    }));
    control("sheet-status").textContent = data.name + (publicTab ? " / Public CSV / " : " / Authorized / ") + data.worksheets.length + " worksheets available";
    draw();
  });
  control("preview").onclick = operate(async () => {
    const version = ++sequence, path = workspacePath();
    control("sheet-status").textContent = "Reading preview…";
    const result = await api(path + "google/preview", "POST", {url: discovered, gids: checked(), public: publicTab});
    if (version !== sequence || path !== workspacePath()) return;
    control("preview-data").replaceChildren(...result.worksheets.map(sheet => {
      const wrapper = node("div"); wrapper.className = "table-wrap";
      const table = node("table"); table.setAttribute("aria-label", sheet.name + " sample");
      const body = node("tbody");
      body.append(...sheet.rows.map((values, index) => row(index + 1, ...values)));
      table.append(body);
      wrapper.append(node("h4", sheet.name), node("p", worksheetCounts(sheet.counts)), table);
      return wrapper;
    }));
    control("sheet-status").textContent = "Preview ready · first five rows and up to twelve columns per worksheet.";
  });

  async function ingest(refreshing) {
    const version = ++sequence, path = workspacePath(), url = refreshing ? control("url").value : discovered;
    const selected = discovered === url ? checked() : [];
    const gids = refreshing && !selected.length ? imported.worksheets.map(sheet => sheet.gid).filter(gid => gid != null) : selected;
    if (gids.length > 10) throw new Error("Discover worksheets and select up to ten to import or refresh at once.");
    control("sheet-status").textContent = refreshing ? "Refreshing imported data…" : "Importing selected worksheets…";
    const result = await api(path + "google", "POST", {url, gids, public: publicTab, use_for_project: useForProject});
    if (version !== sequence || path !== workspacePath()) return;
    imported = result;
    await loadWorkspace();
    await refresh();
    if (version !== sequence || path !== workspacePath()) return;
    if (onImport) await onImport(result.id, result.worksheets[0]?.index);
    if (useForProject && projectEdit === projectId) {
      const current = state.projects.find(item => item.id === projectId);
      $("project-form").elements.spreadsheet.value = current.spreadsheet;
      $("project-form").elements.worksheet.value = current.worksheet;
    }
    control("sheet-status").textContent = result.name + " · data imported from " + result.worksheets.length + " worksheet(s).";
    draw();
  }

  control("import").onclick = operate(() => ingest(false));
  control("refresh").onclick = operate(() => ingest(true));
  control("explore").onclick = operate(() => openImported(imported.id, imported.worksheets[0].index, false));
  control("builder").onclick = operate(() => openImported(imported.id, imported.worksheets[0].index, true));
  return {reset, url: control("url"), useSource(source) {
    if (source?.link && spreadsheetBase(control("url").value) !== spreadsheetBase(source.link)) {
      reset(source.link, "", source);
    }
  }, update(status) {
    if (connection.state === "authorizing" && status.state === "connected") control("setup").open = false;
    connection = status;
    draw();
  }};
}

const projectGoogle = googlePanel("project-google", true);
const sourceGoogle = googlePanel("source-google", false);
const quickGoogle = googlePanel("quick-google", false, (id, index) => chooseQuickSource(id, null, index));
let googleStatusVersion = 0;
async function refreshGoogle() {
  const version = ++googleStatusVersion;
  const status = await api("google/status");
  if (version !== googleStatusVersion) return;
  projectGoogle.update(status);
  sourceGoogle.update(status);
  quickGoogle.update(status);
}
window.setInterval(() => {
  if (!$("projects").hidden || !$("sources").hidden || !$("quick").hidden) {
    refreshGoogle().catch(error => { $("notice").textContent = error.message; });
  }
}, 3000);

