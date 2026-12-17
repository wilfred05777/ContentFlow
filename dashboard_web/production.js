"use strict";

const productionLabel = value => ({external: "Completed externally", completed: "Completed (downloaded and validated locally)", video_ready: "Generated", ready: "Ready", unmapped: "Needs mapping", invalid: "Review required"}[value] || jobLabel(value));
let productionRequest = 0, productionPage = 1;
const productionFilters = {worksheet: "sheet", account: "profile", batch: "batch", day: "day", status: "status"};

async function loadProduction(reset = false, page = 1) {
  const version = ++productionRequest;
  const path = workspacePath();
  const params = new URLSearchParams();
  for (const [key, id] of Object.entries(productionFilters)) {
    const input = $("prod-" + id);
    if (reset) input.value = "";
    if (input.value) params.set(key, input.value);
  }
  $("prod-note").textContent = "Reading saved production records…";
  $("prod-export").removeAttribute("href");
  if (reset) for (const id of ["rows", "activity", "counts"]) $("prod-" + id).replaceChildren();
  try {
    const endpoint = path + "production?" + params;
    const data = await api(endpoint + "&page=" + page);
    if (version !== productionRequest || path !== workspacePath()) return;
    setOptions($("prod-sheet"), [["", "All worksheets"], ...data.worksheets.map(v => [v, v])], params.get("worksheet"));
    setOptions($("prod-profile"), [["", "All profiles"], ...data.accounts.map(p => [p.profile,p.account])], params.get("account"));
    setOptions($("prod-status"), [["", "All statuses"], ...data.statuses.map(v => [v, productionLabel(v)])], params.get("status"));
    const labels = {total: "Records", ready: "Eligible", running: "Active jobs", generating: "Generating"};
    $("prod-counts").replaceChildren(...Object.entries(data.counts).map(([k, n]) =>
      node("p", (labels[k] || productionLabel(k)) + " · " + n)));
    $("prod-counts").append(...Object.entries(data.progress).map(([k,n]) => node("p", ({ready_to_download:"Ready to download",queued:"Queued",remaining:"Remaining",completion:"Completion"})[k] + " " + n)));
    $("prod-note").textContent = data.counts.total ? data.counts.total - data.progress.remaining + " of " + data.counts.total +
      " completed. Preview unmapped worksheets in Quick Start to configure their columns." : "No matching production records.";
    $("prod-rows").replaceChildren(...data.rows.map(j => row(j.sequence, j.blog_keyword, j.worksheet,
      j.physical_row, j.account, j.batch_id, productionLabel(j.status) + ((j.external_video || j.manual_completion) && j.status !== "external" ? " / Completed externally" : ""), j.actual, j.downloaded_at)));
    $("prod-export").href = "/api/" + endpoint + "&export=true";
    productionPage = data.page;
    $("prod-page").textContent = data.page + " of " + data.pages;
    $("prod-prev").disabled = data.page === 1;
    $("prod-next").disabled = data.page === data.pages;
    $("prod-activity").replaceChildren(...data.activity.map(a => {
      const card = node("article");
      card.className = "record-card";
      card.append(node("strong", a.account), node("p", a.created + " notebooks created · " + a.submitted +
        " confirmed submissions · " + a.artifacts + " artifacts observed · " + a.downloads + " downloads"),
        node("p", a.active + " active · " + a.failed + " failed · " + a.restrictions + " restrictions observed"),
        node("p", "Last connection (UTC) · " + (a.connected || "Unknown")),
        node("p", "Last execution (UTC) · " + (a.executed || "Unknown")));
      return card;
    }));
  } catch (error) {
    if (version === productionRequest) $("prod-note").textContent = error.message;
  }
}

for (const id of Object.values(productionFilters)) $("prod-" + id).onchange = () => loadProduction();
$("prod-prev").onclick = () => loadProduction(false, productionPage - 1);
$("prod-next").onclick = () => loadProduction(false, productionPage + 1);
$("prod-reload").onclick = () => loadProduction(false, productionPage);

