"use strict";
importScripts("notebook.js","execution.js");
const dashboard = "http://127.0.0.1:8765/";
const home = "https://notebook.google.com/";
const validDashboard = tab => tab && !tab.incognito && tab.url === dashboard;
chrome.action.onClicked.addListener(async tab => {
  if (!validDashboard(tab)) return;
  const {instance} = await chrome.storage.local.get("instance");
  if (!instance) await chrome.storage.local.set({instance: crypto.randomUUID().replaceAll("-", "")});
  // An extension reload invalidates the old isolated world in already open tabs.
  try {
    await chrome.tabs.sendMessage(tab.id, "paired");
  } catch {
    if (validDashboard(await chrome.tabs.get(tab.id)))
      await chrome.scripting.executeScript({target:{tabId:tab.id},files:["dashboard.js"]});
  }
});

// This function runs in the isolated world of the tab created by this worker.
// Return only interface states and a single visible Google account address.
function inspectNotebook() {
  if (!["https://notebook.google.com", "https://notebooklm.google.com"].includes(location.origin)
      || location.pathname !== "/") return {state: "unknown"};
  const visible = el => el.checkVisibility({opacityProperty: true, visibilityProperty: true}) &&
    el.getClientRects().length > 0 && !el.closest('[aria-hidden="true"],[hidden]');
  const controls = [...document.querySelectorAll('button,a,[role="button"],[role="link"],h1,h2,h3,[role="heading"]')].filter(visible);
  const name = el => (el.getAttribute("aria-label") || el.title || el.innerText || "").trim();
  const accounts = controls.map(name).filter(n => /^Google Account(?:\s|:)/i.test(n));
  const emails = accounts.length === 1 ? accounts[0].match(/[\w.!#$%&'*+/=?^_`{|}~-]+@[\w.-]+\.[a-z]{2,}/ig) : [];
  const notebook = emails?.length === 1 ? emails[0] : "";
  const text = document.body?.innerText || "";
  if (/maximum number of notebooks|notebook limit reached/i.test(text)) return {state:"capacity", notebook};
  if (/video (overview|generation) (quota|limit) (has been )?reached|reached (your|the) (daily )?(limit|quota) for video/i.test(text))
    return {state:"quota", notebook};
  if (/access denied|account is restricted|verify (that )?you.re human/i.test(text)) return {state:"restricted", notebook};
  if (controls.some(el => /^(sign in|log in|try notebooklm|try gemini notebook)$/i.test(name(el)))) return {state:"sign_in"};
  const ready = controls.some(el => /^(create (a |new )?notebook|create new|new notebook|(my|your|recent) notebooks)\s*\+?$/i.test(name(el)));
  return {state: ready && notebook ? "homepage" : "unknown", notebook};
}

async function observe(tab, action, link) {
  let owned = link.tabId ? await chrome.tabs.get(link.tabId).catch(() => null) : null;
  if (owned?.windowId !== tab.windowId) owned = null;
  if (!owned && action !== "check") {
    owned = await chrome.tabs.create({windowId: tab.windowId, url: home, active: true});
    link.tabId = owned.id;
    return {state:"checking"};
  }
  if (!owned) return {state:link.tabId ? "closed" : "idle"};
  if (action === "open") await chrome.tabs.update(owned.id, {active:true});
  if (owned.status === "loading") return {state:"checking"};
  // No host access to Google sign-in pages. Never inspect or fill credentials.
  if (!owned.url) return {state:"unknown"};
  if (!["https://notebook.google.com", "https://notebooklm.google.com"].includes(new URL(owned.url).origin))
    return {state:"unknown"};
  const [frame] = await chrome.scripting.executeScript({target:{tabId:owned.id}, func:inspectNotebook});
  return frame?.result || {state:"unknown"};
}

async function report(message, tab) {
  const {instance} = await chrome.storage.local.get("instance");
  if (!instance) return {state:"unpaired"};
  const slot = "dashboard-" + tab.id;
  const old = (await chrome.storage.session.get(slot))[slot];
  // Reuse only our verification tab. Never carry approval or a batch into a new document.
  const link = old?.session === message.session ? old : {session:message.session,tabId:old?.tabId};
  const permission = "approval-" + tab.id;
  if (message.action === "authorize") {
    if (!link.token) return {state:"unpaired"};
    await chrome.storage.session.set({[permission]:{session:link.session,expires:Date.now()+90000}});
    return {state:"armed"};
  }
  const replies = [];
  const started = Date.now();
  let inflight = 0, active;
  do {
    const {email} = await chrome.identity.getProfileUserInfo({accountStatus:"ANY"}).catch(() => ({}));
    const observation = await observe(tab, message.action, link).catch(() => ({state:"unknown"}));
    if (message.action !== "check") await chrome.storage.session.set({[slot]:link});
    message.action = "check";
    const headers = {"Content-Type":"application/json", "X-ContentFlow":"companion"};
    if (link.token) headers.Authorization = "Bearer " + link.token;
    const response = await fetch(dashboard + "api/companion/report", {
      method:"POST", credentials:"omit", redirect:"error", headers, signal:AbortSignal.timeout(10000),
      body:JSON.stringify({session:link.session, instance, email:email || "", ...observation,
        extension_version:chrome.runtime.getManifest().version,
        adapter:typeof executeNotebook === "function" && typeof notebookStep === "function" && typeof executionProtocol === "string" ? executionProtocol : "",
        reply:replies.shift()})
    });
    if (response.status === 403 || response.status === 410) return {state:"expired"};
    if (!response.ok) return {state:"error"};
    const data = await response.json();
    if (!link.token) {
      link.token = data.token;
      await chrome.storage.session.set({[slot]:link});
    } else if (data.token !== link.token) return {state:"expired"};
    active = data.active;
    if (data.command && active && observation.state === "homepage" &&
        email?.toLowerCase() === observation.notebook?.toLowerCase() && data.command.email === email.toLowerCase()) {
      const command = data.command;
      if (!Number.isInteger(data.batch) || link.batch !== data.batch) {
        // A heartbeat can receive the first command while the trusted click
        // is still persisting its grant. Never retry the command itself.
        let grant = (await chrome.storage.session.get(permission))[permission];
        for (let attempt = 0; attempt < 5 && grant?.session !== link.session; attempt++) {
          await sleep(100);
          grant = (await chrome.storage.session.get(permission))[permission];
        }
        if (!Number.isInteger(data.batch) || grant?.session !== link.session || grant.expires < Date.now()) {
          replies.push({id:command.id,error:"approval"});
          continue;
        }
        await chrome.storage.session.remove(permission);
        link.batch = data.batch;
        await chrome.storage.session.set({[slot]:link});
      }
      inflight++;
      executeNotebook(command,tab,link.session).catch(() => ({error:"closed"})).then(result => {
        replies.push({id:command.id,...result});
        inflight--;
      });
    }
    if (active) await sleep(inflight ? 350 : 150);
  } while (active && (inflight || replies.length || Date.now() - started < 12000));
  if (!active) {
    if (link.batch) {
      delete link.batch;
      await chrome.storage.session.set({[slot]:link});
    }
    for (const key of taskTabs.keys()) if (key.startsWith(link.session + "/")) taskTabs.delete(key);
  }
  return {state:"connected"};
}

chrome.runtime.onMessage.addListener((message, sender, reply) => {
  if (sender.id !== chrome.runtime.id || sender.frameId !== 0 || sender.url !== dashboard ||
      sender.tab?.incognito || !Number.isInteger(sender.tab?.id) ||
      !["open","verify","check","authorize"].includes(message?.action) || !/^[a-f0-9]{64}$/.test(message.session)) return;
  report(message, sender.tab).then(reply, () => reply({state:"error"}));
  return true;
});
chrome.tabs.onRemoved.addListener(id => chrome.storage.session.remove(["dashboard-" + id, "approval-" + id]));
