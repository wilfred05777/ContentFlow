"use strict";
const $ = id => document.getElementById(id);
const fields = ["blog_keyword", "blog_url", "sequence", "prompt"];
const retryable = new Set(["pending", "failed", "blocked", "cancelled"]);
const resumable = job => retryable.has(job.status) || job.missing_output;
const selected = new Set();
let state, projectId = 1, projectEdit = 1, previewInput, refreshVersion = 0;
let notebookConnection = null, workspaceSession = "", workspaceConnection = null;
function executionConnection() { return workspaceMode() ? workspaceConnection : notebookConnection; }
function workspaceMode() { return Boolean(state?.live && !$("use-dedicated").checked); }

function notebookProfileName(id = notebookConnection?.selected) {
  return notebookConnection?.profiles.find(profile => profile.id === id)?.name || "Unverified profile";
}

function node(tag, value) {
  const item = document.createElement(tag);
  if (value != null) item.textContent = value;
  return item;
}

async function api(path, method = "GET", data) {
  const response = await fetch("/api/" + path, {
    method, headers: {"Content-Type": "application/json", "X-ContentFlow": "dashboard",
      ...(workspaceMode() ? {"X-Workspace": workspaceSession || "unpaired"} : {})},
    body: data == null ? undefined : JSON.stringify(data)
  }).catch(() => { throw new Error("ContentFlow is unavailable. Check that the local Windows dashboard is running."); });
  const result = await response.json();
  if (response.status === 404 && result.detail === "Not Found") {
    throw new Error("Dashboard endpoint unavailable (" + method + " /api/" + path.split("?")[0] + "). Restart ContentFlow and reload.");
  }
  if (!response.ok) {
    const issue = Array.isArray(result.detail) ? result.detail[0] : null;
    const error = new Error(typeof result.detail === "string" ? result.detail :
      issue?.msg ? (issue.loc?.slice(1).join(".") || "Request") + ": " + issue.msg : "Check the submitted fields.");
    error.status = response.status;
    error.issue = issue;
    throw error;
  }
  return result;
}

function perform(action) {
  return async event => {
    event?.preventDefault();
    try { await action(event); } catch (error) { $("notice").textContent = error.message; }
  };
}

function show(view) {
  if (view === "production") loadProduction(true);
  if (view === "quick" && workspaceMode() && typeof pollWorkspace === "function") pollWorkspace();
  const menuWasOpen = $("dashboard-nav").hasAttribute("data-open");
  document.querySelectorAll("main section").forEach(section => section.hidden = section.id !== view);
  (view === "quick" ? $("quick-project-slot") : document.querySelector("main header")).prepend($("project-label"));
  const activeLink = document.querySelector('nav [data-view="' + view + '"]');
  $("breadcrumb").textContent = "ContentFlow / " + (activeLink?.textContent || view);
  document.title = (activeLink?.textContent || view) + " | ContentFlow";
  document.querySelectorAll("nav [data-view]").forEach(button => {
    if (button.dataset.view === view) button.setAttribute("aria-current", "page");
    else button.removeAttribute("aria-current");
  });
  if (activeLink?.closest("details")) activeLink.closest("details").open = true;
  setMenu(false);
  if (menuWasOpen) {
    const heading = $(view)?.querySelector("h2");
    if (heading) { heading.tabIndex = -1; heading.focus(); }
  }
}

function setMenu(open) {
  $("dashboard-nav").toggleAttribute("data-open", open);
  $("menu-toggle").setAttribute("aria-expanded", String(open));
}
$("menu-toggle").onclick = () => setMenu($("menu-toggle").getAttribute("aria-expanded") !== "true");
document.addEventListener("keydown", event => {
  if (event.key === "Escape" && $("dashboard-nav").hasAttribute("data-open")) {
    setMenu(false);
    $("menu-toggle").focus();
  }
});

function options(select, values, current, label) {
  select.replaceChildren(...values.map(value => {
    const item = node("option", label(value));
    item.value = value.id ?? value;
    return item;
  }));
  select.value = current;
}

function link(text, href, internal = false) {
  if (!href || (!internal && !/^https?:\/\//i.test(href))) return node("span", text || "—");
  const item = node("a", text);
  item.href = href;
  if (!internal) { item.target = "_blank"; item.rel = "noopener noreferrer"; }
  return item;
}

function row(...values) {
  const item = node("tr");
  values.forEach(value => {
    const cell = node("td");
    if (value instanceof Node) cell.append(value);
    else cell.textContent = value ?? "—";
    item.append(cell);
  });
  return item;
}

function visibleJobs() {
  const q = $("search").value.toLowerCase();
  const min = $("first").value === "" ? 0 : Number($("first").value);
  const max = $("last").value === "" ? Infinity : Number($("last").value);
  return state.jobs.filter(job => Number(job.sequence) >= min && Number(job.sequence) <= max
    && (!$("workflow-filter").value || job.provenance?.workflow === $("workflow-filter").value)
    && (!$("status-filter").value || job.status === $("status-filter").value)
    && [job.sequence, job.blog_keyword, job.blog_url, job.prompt].some(value => value.toLowerCase().includes(q)));
}

function projectBatchSize() {
  return state.projects.find(project => project.id === projectId)?.default_batch_size ?? state.settings.batch_size;
}

function selectionUI() {
  $("selection").textContent = selected.size + " selected";
  const jobs = state.jobs.filter(job => selected.has(job.id));
  const groups = new Set(jobs.map(job => job.provenance?.plan_id ?? ""));
  const limit = jobs[0]?.provenance?.batch_size ?? projectBatchSize();
  $("start").disabled = !selected.size || selected.size > limit || groups.size > 1 || active();
  const connection = executionConnection();
  if (state.live && (!connection?.verified || connection.busy || (workspaceMode() &&
      jobs.some(j => j.provenance?.profile !== connection.selected || j.provenance.email !== connection.verified_account)))) $("start").disabled = true;
  const mismatch = state.live && jobs.find(j => j.provenance && (j.provenance.profile !== connection?.selected ||
    j.provenance.email !== connection?.verified_account));
  const held = state.live && typeof lastRestriction !== "undefined" && lastRestriction &&
    lastRestriction.account === connection?.verified_account && jobs.some(j =>
      j.provenance?.action !== "queue_download" && ["pending","source_intent","source_verified","notebook_created"].includes(j.checkpoint));
  if (held || mismatch) $("start").disabled = true;
  if ($("start").disabled) $("selection").textContent += " - " + (active() ? "Wait for the current batch." :
    held ? "Check the generation hold in Google Accounts." : !selected.size ? "Select eligible jobs." : groups.size > 1 ? "Choose jobs from one approved plan." :
    selected.size > limit ? "Select at most " + limit + " jobs." : mismatch ?
      "Verify the original profile for " + (mismatch.provenance.email || mismatch.account) : "Verify the Notebook connection.");
}

function active() { return ["running", "paused"].includes(state.batch?.status); }

const jobLabels = {
  web_search_submitted: "Web search submitted", source_imported: "Source imported",
  source_title_found: "Source title found", source_title_clicked: "Source title clicked",
  source_guide_opened: "Source guide opened", video_overview_found: "Video Overview found",
  video_overview_clicked: "Video Overview clicked", short_selected: "Short selected",
  custom_topic_found: "Custom topic found", video_overview_located: "Video Overview located",
  customization_opened: "Customization dialog opened", short_verified: "Short format verified",
  custom_topic_located: "Custom topic located", prompt_inserted: "Prompt inserted",
  prompt_verified: "Prompt verified", generate_now_available: "Generate now available",
  generate_now_clicked: "Generate now clicked", generation_confirmed: "Generation submission confirmed",
  generate_later_available: "Generate later available", generate_later_clicked: "Generate later clicked",
  pending: "Pending", queued: "Queued", opening_notebook: "Opening notebook", notebook_created: "Notebook created",
  running: "Running", paused: "Paused", blocked: "Blocked",
  source_importing: "Importing source", source_verified: "Source verified", awaiting_artifact: "Waiting for submission confirmation", generation_submitted: "Generation submitted",
  generating: "Generating", video_ready: "Generated", downloading: "Downloading", validating: "Validating",
  validating_video: "Validating MP4", downloaded: "Downloaded", completed: "Completed", failed: "Failed",
  cancelled: "Cancelled", submission_unconfirmed: "Submission unconfirmed", submitted: "Submitted",
  ready: "Video ready", validated: "Validated"
};
const jobLabel = value => jobLabels[value] || value;
const dateTime = new Intl.DateTimeFormat(undefined, {timeZone:"Asia/Manila", dateStyle: "medium", timeStyle: "short"});

function timestamp(value) {
  if (!value) return node("span", "Time unavailable");
  const utc = /^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$/.test(value) ? value.replace(" ", "T") + "Z" : value;
  const date = new Date(utc);
  if (Number.isNaN(date.getTime())) return node("span", value);
  const time = node("time", dateTime.format(date));
  time.dateTime = date.toISOString();
  return time;
}

function reviewJob(id, sequence, select = false) {
  $("search").value = sequence;
  $("workflow-filter").value = ""; $("status-filter").value = "";
  $("first").value = ""; $("last").value = "";
  if (select) { selected.clear(); selected.add(id); }
  renderJobs();
  show("jobs");
  const visible = matchMedia("(min-width: 1024px)").matches ? $("job-rows") : $("job-cards");
  const detail = visible.querySelector(`details[data-job="${id}"]`);
  if (detail) { detail.open = true; detail.querySelector("summary").focus(); }
}

function renderJobs() {
  const filter = $("status-filter");
  options(filter, ["", ...new Set(state.jobs.map(job => job.status))], filter.value, value => value || "All statuses");
  const workflows = $("workflow-filter");
  options(workflows, ["", ...new Set(state.jobs.map(job => job.provenance?.workflow).filter(Boolean))],
    workflows.value, value => value || "All workflows");
  const cards = [];
  $("job-rows").replaceChildren(...visibleJobs().map(job => {
    const tick = node("input");
    tick.type = "checkbox";
    tick.setAttribute("aria-label", "Select sequence " + job.sequence);
    tick.checked = selected.has(job.id);
    tick.disabled = !resumable(job);
    function choose(checked) {
      if (checked) selected.add(job.id); else selected.delete(job.id);
      document.querySelectorAll(`input[data-job-selection="${job.id}"]`).forEach(box => box.checked = checked);
      selectionUI();
    }
    tick.dataset.jobSelection = job.id;
    tick.onchange = () => choose(tick.checked);
    const detail = node("details");
    const open = $("job-rows").querySelector(`details[data-job="${job.id}"]`)?.open;
    detail.dataset.job = job.id;
    detail.open = Boolean(open);
    detail.append(node("summary", "Details"), node("p", job.account), timestamp(job.updated_at), node("pre", job.prompt), node("p", "Checkpoint " + job.checkpoint));
    if (job.provenance) {
      const p = job.provenance;
      detail.append(node("p", [p.workflow, p.source, p.worksheet, "Row " + job.record_id].join(" ? ")),
        node("pre", JSON.stringify(JSON.parse(p.record).inputs, null, 2)));
    }
    if (job.output_path) detail.append(node("p", job.output_path));
    const sourceStatus = job.provenance?.action === "queue_download" ? "Existing video only"
      : job.checkpoint === "source_intent" ? "Import requested"
      : ["pending", "notebook_intent", "notebook_created"].includes(job.checkpoint) ? "Pending" : "Source ready";
    const status = active() && state.batch.id === job.batch_id && state.batch.status === "paused" && !resumable(job) && job.status !== "completed" ? "Paused" :
      resumable(job) && /sign.in|authentication|account missing|account changed/i.test(job.error || "") ? "Authentication required" :
      resumable(job) && ["generation_intent","notebook_intent","source_intent"].includes(job.checkpoint) ? "Recovery required" :
      job.status === "validating" && job.checkpoint === "notebook_intent" ? "Creating notebook" :
      job.missing_output ? "Recovery required - MP4 missing" :
      job.status !== "completed" && ["video_ready","downloading","downloaded"].includes(job.checkpoint) && resumable(job) ? "Generated - recover download" :
      job.status === "blocked"
      ? (/maximum number of notebooks|notebook limit|capacity/i.test(job.error) ? "Blocked by Notebook account capacity"
        : /quota|HTTP 429/i.test(job.error) ? "Quota reached" : "Requires manual intervention")
      : jobLabel(job.status);
    const card = node("article");
    card.className = "record-card";
    const title = node("div");
    title.className = "record-card-title";
    const mobileTick = tick.cloneNode(true);
    mobileTick.checked = tick.checked;
    mobileTick.onchange = () => choose(mobileTick.checked);
    const checkboxLabel = node("label"), badge = node("span", status);
    checkboxLabel.className = "record-toggle";
    checkboxLabel.append(mobileTick);
    badge.className = "status-chip";
    badge.dataset.status = job.status;
    title.append(checkboxLabel, node("strong", "Sequence " + job.sequence), badge);
    const mobileDetails = node("details");
    mobileDetails.dataset.job = job.id;
    mobileDetails.open = Boolean($("job-cards").querySelector(`details[data-job="${job.id}"]`)?.open);
    const updated = node("p", "Updated ");
    updated.append(timestamp(job.updated_at));
    mobileDetails.append(node("summary", "Job details"), node("p", "Source " + sourceStatus),
      updated, link(job.notebook_url, job.notebook_url),
      node("p", job.output_path?.split(/[\\/]/).pop()), node("pre", job.prompt));
    mobileDetails.append(node("p",job.account));
    card.append(title, node("h3", job.blog_keyword || "Job " + job.id), node("p", job.error), mobileDetails);
    cards.push(card);
    return row(tick, job.sequence, job.blog_keyword, link(job.blog_url, job.blog_url), detail,
      link(job.notebook_url, job.notebook_url), status, sourceStatus, jobLabel(job.video_status),
      jobLabel(job.download_status), job.output_path?.split(/[\\/]/).pop(), job.error);
  }));
  $("job-cards").replaceChildren(...cards);
  selectionUI();
}

let jobRenderKey = "", downloadRenderKey = "";
function render() {
  $("mode").textContent = state.live ? "Live mode · per-batch approval required" : "Demo mode · no Google activity";
  $("source").options[1].disabled = !state.live;
  options($("project"), state.projects, projectId, p => p.name);
  const status = state.batch?.status;
  const projectBatch = state.project_batch;
  $("batch").textContent = projectBatch ? `Batch ${projectBatch.id} · ${projectBatch.status}` : "No batches for this project";
  const projectBatchActive = active() && projectBatch?.id === state.batch.id;
  if (active() && !projectBatchActive) $("batch").textContent += " · Another project has an active batch";
  for (const id of selected) {
    if (!state.jobs.some(job => job.id === id && resumable(job))) selected.delete(id);
  }
  const counts = [
    ["Projects", state.metrics.projects],
    ["Data sources", state.metrics.sources],
    ["Saved workflows", state.metrics.workflows],
    ["Imported jobs", state.jobs.length],
    ["Pending jobs", state.jobs.filter(job => job.status === "pending").length],
    ["Active generations", state.jobs.filter(job => ["awaiting_artifact", "generation_submitted", "generating"].includes(job.status)).length],
    ["Completed downloads", state.downloads.length],
    ["Failed jobs", state.jobs.filter(job => job.status === "failed").length],
    ["Blocked jobs", state.jobs.filter(job => job.status === "blocked").length]
  ];
  $("counts").replaceChildren(...counts.map(([name, count]) => node("p", `${name} · ${count}`)));
  const batchJobs = state.jobs.filter(job => projectBatch && job.batch_id === projectBatch.id);
  const resolved = batchJobs.filter(job => ["completed", "failed", "blocked", "cancelled"].includes(job.status)).length;
  $("progress").textContent = batchJobs.length ? `${resolved} of ${batchJobs.length} resolved for this project` : "No jobs in the current batch for this project.";
  $("jobs-progress").textContent = $("progress").textContent;
  $("quick-progress").textContent = $("progress").textContent +
    " | Validated downloads: " + state.downloads.length +
    " | Files needing review: " + state.unavailable_downloads.length;
  document.querySelectorAll("[data-batch]").forEach(button => {
    button.disabled = (workspaceMode() && !workspaceConnection?.controls) || !projectBatchActive || (button.dataset.batch === "pause" && status === "paused")
      || (button.dataset.batch === "resume" && status !== "paused");
  });
  const jobKey = projectId + ":" + status + ":" + JSON.stringify(state.jobs.map(job => [job.id, job.status, job.updated_at, job.error, job.checkpoint, job.output_path, job.missing_output]));
  if (jobKey !== jobRenderKey) {
    jobRenderKey = jobKey;
    renderJobs();
  } else selectionUI();
  const totals = [
    ["Pending", ["pending"]], ["Queued", ["queued"]], ["Running", ["validating", "opening_notebook", "notebook_created",
      "source_importing", "source_verified", "video_ready", "downloading", "validating_video", "downloaded"]],
    ["Generating", ["awaiting_artifact", "generating", "generation_submitted"]], ["Completed", ["completed"]],
    ["Failed", ["failed"]], ["Blocked", ["blocked"]]
  ];
  $("job-summary").replaceChildren(...totals.map(([label, statuses]) =>
    label === "Completed" ? node("p", "Completed " + state.downloads.length) :
    node("p", label + " · " + state.jobs.filter(job => statuses.includes(job.status)).length)));
  if (typeof updateQuickStart === "function") updateQuickStart();
  if (typeof drawNotebookConnection === "function") drawNotebookConnection();
  $("download-note").textContent = state.downloads.length
    ? (state.live ? "" : "Demo files are synthetic container fixtures.")
    : (state.live ? "No validated videos for this project yet." : "No demo files for this project yet.");
  const downloadKey = projectId + ":" + JSON.stringify([state.downloads, state.unavailable_downloads].map(jobs =>
    jobs.map(job => [job.id, job.filename, job.file_size, job.downloaded_at, job.account])));
  if (downloadKey !== downloadRenderKey) {
    downloadRenderKey = downloadKey;
    renderDownloads();
  }
  renderEvents();
}

function renderDownloads() {
  const validIds = new Set(state.downloads.map(job => job.id)), cards = [];
  $("download-rows").replaceChildren(...[...state.downloads, ...state.unavailable_downloads].map(job => {
    const valid = validIds.has(job.id);
    const path = `/api/projects/${job.project_id}/downloads/${job.id}`;
    function fileActions() {
      const actions = node("div");
      actions.className = "record-actions";
      if (valid) actions.append(link("Download MP4", path, true));
      if (valid && state.live) {
        actions.append(button("Preview video", () => {
          $("video-dialog-title").textContent = job.video_title;
          $("video-status").textContent = "Loading video…";
          $("video-preview").src = path + "?preview=true";
          $("video-dialog").showModal();
        }), button("Play on Windows host", perform(async () => {
          await api(`projects/${job.project_id}/downloads/${job.id}/play`, "POST");
          $("notice").textContent = "Opened the video in the Windows player.";
        })));
      }
      actions.append(button("Review job", () => reviewJob(job.id, job.sequence)));
      return actions;
    }
    const card = node("article");
    card.className = "record-card";
    const status = valid ? "Validated" : "Missing, unreadable or invalid";
    const bytes = new Intl.NumberFormat().format(job.file_size ?? 0) + " bytes";
    const fileMeta = node("p", bytes + " · ");
    fileMeta.append(timestamp(job.downloaded_at));
    card.append(node("h3", job.video_title), node("p", "Sequence " + job.sequence + " · " + status),
      node("p", job.account), node("p", job.filename), fileMeta, fileActions());
    cards.push(card);
    return row(job.sequence, job.video_title, job.account, job.filename, bytes, timestamp(job.downloaded_at), status, fileActions());
  }));
  $("download-cards").replaceChildren(...cards);
}

$("video-preview").onloadedmetadata = () => { $("video-status").textContent = ""; };
$("video-preview").onerror = () => {
  if ($("video-dialog").open) $("video-status").textContent = "This video could not be played in the browser. Use Download MP4 to save the file.";
};
$("video-dialog").onclose = () => {
  $("video-preview").pause();
  $("video-preview").removeAttribute("src");
  $("video-preview").load();
};

function renderEvents() {
  const formatEvent = event => node("li", [timestamp(event.created_at).textContent, jobLabel(event.previous_status), jobLabel(event.status),
    event.batch_id && "Batch " + event.batch_id, event.record_id && "Row " + event.record_id,
    event.attempts && "Attempts " + event.attempts,
    event.job_id ? "Job " + event.job_id : "", event.detail].filter(Boolean).join(" · "));
  $("recent").replaceChildren(...state.events.slice(0, 6).map(formatEvent));
  const severity = {"failed": 2, "blocked": 1, "interrupted": 1};
  const level = {"INFO": 0, "WARNING": 1, "ERROR": 2}[state.settings.log_level];
  $("events").replaceChildren(...state.events.filter(event => (severity[event.status] || 0) >= level
    && (!$("log-batch").value || event.batch_id === Number($("log-batch").value))
    && (!$("log-job").value || event.job_id === Number($("log-job").value))).map(formatEvent));
}

async function refresh() {
  const version = ++refreshVersion;
  const fresh = await api("state?project_id=" + projectId);
  if (version === refreshVersion) {
    const changed = state && JSON.stringify(state.events) !== JSON.stringify(fresh.events);
    state = fresh;
    render();
    if (changed && !$("production").hidden) loadProduction(false, productionPage);
  }
}

function fill(form, data) {
  for (const [key, value] of Object.entries(data)) {
    if (form.elements.namedItem(key)) form.elements.namedItem(key).value = value;
  }
}

function projectForm(id) {
  projectEdit = id;
  const project = state.projects.find(item => item.id === id) || {
    name: "", prefix: "", spreadsheet: "", worksheet: "", output_dir: "", default_workflow: "", default_batch_size: "",
    columns: {blog_keyword: "A", blog_url: "B", sequence: "C", prompt: "D"}
  };
  fill($("project-form"), {...project, ...project.columns});
  updateProjectOutputHint();
  if (typeof syncProjectGoogle === "function") syncProjectGoogle(project);
  if (typeof updateDefaultWorkflows === "function") updateDefaultWorkflows(project);
}

function updateProjectOutputHint() {
  const form = $("project-form");
  const prefix = form.elements.prefix.value;
  form.elements.output_dir.placeholder = /^[A-Z0-9]{1,12}$/.test(prefix)
    ? `${projectEdit ? state.settings.output_dir : "output"}/${prefix}` : "Derived from project prefix";
}
$("project-form").elements.prefix.oninput = updateProjectOutputHint;

function clearPreview() {
  previewInput = null;
  $("preview-summary").textContent = "";
  $("preview-errors").replaceChildren();
  $("preview-rows").replaceChildren();
  $("import-selected").disabled = true;
}

document.querySelectorAll("[data-view]").forEach(button => button.onclick = () => show(button.dataset.view));
$("open-output").onclick = perform(async () => {
  const result = await api(`projects/${projectId}/open-output`, "POST");
  $("notice").textContent = `Opened ${result.path}`;
});
function rememberProject() {
  try { localStorage.setItem("contentflow.project." + state.live, String(projectId)); }
  catch { /* Disabled storage does not prevent project selection. */ }
}

async function switchProject(id) {
  projectId = id; selected.clear(); clearPreview(); clearQuick();
  sourceList = []; savedList = []; workflowKey = workflowVersion = draftPlan = null;
  $("saved-workflows").replaceChildren();
  $("start").disabled = true;
  if (state.live) {
    await api(`projects/${id}/select`, "POST");
    await refreshNotebook();
  }
  await refresh();
  if (id !== projectId) return;
  rememberProject();
  projectForm(id);
  await loadWorkspace(true);
  if (!$("production").hidden) loadProduction(true);
}
$("project").onchange = perform(() => switchProject(Number($("project").value)));
$("new-project").onclick = () => projectForm(null);
$("project-form").onsubmit = perform(async () => {
  const data = Object.fromEntries(new FormData($("project-form")));
  data.default_batch_size = data.default_batch_size ? Number(data.default_batch_size) : null;
  data.columns = Object.fromEntries(fields.map(key => [key, data[key].trim().toUpperCase()]));
  fields.forEach(key => delete data[key]);
  const result = await api("projects" + (projectEdit ? "/" + projectEdit : ""), projectEdit ? "PUT" : "POST", data);
  const changed = projectId !== result.id;
  if (changed) await switchProject(result.id);
  else { invalidateQuick(); await refresh(); projectForm(projectId); updateQuickOutputHint(); }
  $("notice").textContent = "Project saved.";
});
$("settings-form").onsubmit = perform(async () => {
  const data = Object.fromEntries(new FormData($("settings-form")));
  for (const key of ["batch_size", "concurrency", "pacing_seconds", "sign_in_seconds", "navigation_ms", "generation_seconds"]) {
    data[key] = Number(data[key]);
  }
  await api("settings", "PUT", data); invalidateQuick(); await refresh(); updateQuickOutputHint(); $("notice").textContent = "Settings saved.";
});
$("import-form").onsubmit = perform(async () => {
  clearPreview();
  const csv = $("source").value === "csv";
  const file = $("csv").files[0];
  if (csv && !file) throw new Error("Choose a CSV file.");
  if (file && file.size > 2000000) throw new Error("CSV exceeds 2 MB.");
  const currentProject = projectId;
  const result = await api(`projects/${currentProject}/preview`, "POST",
    {csv_text: csv ? await file.text() : null, header: $("header-row").checked});
  if (currentProject !== projectId) return;
  previewInput = result.preview_id;
  $("preview-summary").textContent = `${result.records.length} valid rows · ${result.errors.length} issues`;
  $("preview-errors").replaceChildren(...result.errors.map(error => node("li", `Row ${error.row} · ${error.error}`)));
  $("preview-rows").replaceChildren(...result.records.map(record => {
    const label = node("label");
    const tick = node("input");
    tick.type = "checkbox"; tick.checked = true; tick.value = record.sequence;
    label.append(tick, document.createTextNode(` ${record.sequence} · ${record.blog_keyword} · ${record.blog_url}`),
      node("details"));
    label.lastChild.append(node("summary", "Prompt"), node("pre", record.prompt));
    return label;
  }));
  $("import-selected").disabled = !result.records.length;
});
$("import-selected").onclick = perform(async () => {
  const checked = Array.from($("preview-rows").querySelectorAll("input:checked"), tick => tick.value);
  if (!checked.length) throw new Error("Select at least one previewed record.");
  const result = await api(`projects/${projectId}/import`, "POST", {preview_id: previewInput, selected: checked});
  clearPreview(); await refresh();
  $("notice").textContent = `${result.inserted} added · ${result.duplicates} already present`;
});
for (const id of ["log-batch", "log-job"]) $(id).oninput = () => { if (state) render(); };
for (const id of ["search", "status-filter", "workflow-filter", "first", "last"]) $(id).oninput = () => renderJobs();
$("clear-selection").onclick = () => { selected.clear(); renderJobs(); };
for (const [id, predicate] of [
  ["select-generated", j => resumable(j) && (j.missing_output || ["video_ready","downloaded","downloading"].includes(j.checkpoint) || j.provenance?.action === "queue_download")],
  ["select-failed", j => j.status === "failed"],
  ["select-recovery", j => j.missing_output || ["blocked","cancelled"].includes(j.status)],
  ["select-unfinished", resumable], ["select-pending", job => job.status === "pending"], ["select-range", job => retryable.has(job.status)]]) {
  $(id).onclick = () => {
    selected.clear();
    const jobs = visibleJobs().filter(predicate);
    $("notice").textContent = jobs.length ? "Review the first matching plan and click Start selected batch to approve." : "No matching visible jobs. Check the filters.";
    const group = jobs[0]?.provenance?.plan_id;
    jobs.filter(job => job.provenance?.plan_id === group)
      .slice(0, jobs[0]?.provenance?.batch_size ?? projectBatchSize()).forEach(job => selected.add(job.id));
    renderJobs();
  };
}
$("start").onclick = perform(async () => {
  if (workspaceMode() && !workspaceConnection?.verified) throw new Error($("workspace-status").textContent);
  const currentProject = projectId, ids = [...selected];
  const sequences = state.jobs.filter(job => selected.has(job.id)).map(job => job.sequence).join(", ");
  const downloadOnly = state.jobs.filter(job => selected.has(job.id)).every(job => job.provenance?.action === "queue_download" || job.missing_output || ["video_ready","downloading","downloaded"].includes(job.checkpoint));
  const operation = downloadOnly ? "Open the selected notebooks and download their completed videos."
    : "Create or resume notebooks, import article URLs, submit exact prompts for Short videos, and download completed videos.";
  const connection = executionConnection(), notebookProfile = connection?.selected;
  const project = state.projects.find(p => p.id === currentProject);
  const approved = state.live && window.confirm(`Approve ${project.name} (${project.prefix}), sequences ${sequences}, destination ${project.output_dir || state.settings.output_dir + "/" + project.prefix}, using ${workspaceMode() ? "Current Chrome workspace" : notebookProfileName(notebookProfile)} (${connection.verified_account})? ${operation} Confirm that this Notebook account is authorized for the selected client data.`);
  if (state.live && !approved) return;
  await api("batches", "POST", {project_id: currentProject, ids, live_approval: approved,
    notebook_profile: notebookProfile, selection_revision: connection?.selection_revision});
  selected.clear(); await refresh();
});
document.querySelectorAll("[data-batch]").forEach(button => button.onclick = perform(async () => {
  if (button.dataset.batch === "cancel" && !confirm("Cancel the current batch?")) return;
  await api("batches/" + button.dataset.batch, "POST"); await refresh();
}));
perform(async () => {
  await refresh();
  let saved;
  try { saved = Number(localStorage.getItem("contentflow.project." + state.live)); }
  catch { /* Use the initial project. */ }
  if (saved !== projectId && state.projects.some(project => project.id === saved)) {
    projectId = saved;
    await refresh();
  }
  projectForm(projectId); fill($("settings-form"), state.settings); show("quick");
  await loadWorkspace(true); await refreshGoogle();
  window.setInterval(() => refresh().catch(error => { $("notice").textContent = error.message; }), 1500);
})();
