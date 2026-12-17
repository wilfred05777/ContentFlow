"use strict";
const executionProtocol = "notebook-v3";
const taskTabs = new Map();
const transfers = new Map();
const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));
function safeNotebook(raw) {
  try {
    const u = new URL(raw);
    return ["https://notebook.google.com","https://notebooklm.google.com"].includes(u.origin) &&
      !u.username && !u.password && /^\/notebook\/[0-9a-f-]+\/?$/i.test(u.pathname) ? u.pathname.replace(/\/$/,"") : "";
  } catch { return ""; }
}

// Only name an MP4 whose referrer identifies the exact notebook awaiting
// transfer. No broad download searches, redirects or URL/token forwarding.
chrome.downloads.onDeterminingFilename.addListener((item, suggest) => {
  const entry = transfers.get(safeNotebook(item.referrer));
  if (!entry || entry.id != null || item.incognito || item.byExtensionId ||
      !(/\.mp4$/i.test(item.filename) || item.mime === "video/mp4") || Date.now() > entry.deadline) return;
  entry.id = item.id;
  suggest({filename:"ContentFlow/" + entry.name, conflictAction:"uniquify"});
});

async function downloadArtifact(command, run) {
  const {name,url} = command.args;
  const path = safeNotebook(url);
  if (!path || transfers.has(path) || !/^[0-9a-f]{48}\.mp4$/.test(name)) return {error:"download"};
  const entry = {name, deadline:command.deadline};
  transfers.set(path,entry);
  try {
    const result = await run();
    if (result.error) return result;
    while (Date.now() < command.deadline - 2000) {
      if (entry.id != null) {
        const [item] = await chrome.downloads.search({id:entry.id});
        if (!item || item.state === "interrupted") break;
        if (item.state === "complete") {
          if (!item.exists || !item.filename.replaceAll("\\","/").endsWith("/ContentFlow/" + name)) break;
          return {value:name};
        }
      }
      await sleep(500);
    }
    return {error:"download"};
  } finally {
    transfers.delete(path);
  }
}

const commands = new Set(["home","open","create","check","prepareSource","submitSource","verifySource",
  "hasVideo","rename","prepareShort","generate","generateLater","video","download"]);
async function executeNotebook(command, tab, session) {
  const {operation, args, deadline, email, page} = command;
  if (!commands.has(operation) || !/^[0-9a-f]{32}$/.test(page) || !email || !(deadline > Date.now()))
    return {error:"control"};
  const dashboardTab = await chrome.tabs.get(tab.id);
  const {email:current} = await chrome.identity.getProfileUserInfo({accountStatus:"ANY"});
  if (current?.toLowerCase() !== email || !validDashboard(dashboardTab) || dashboardTab.windowId !== tab.windowId)
    return {error:"mismatch"};
  const slot = session + "/" + page;
  let id = taskTabs.get(slot);
  if (operation === "home" || operation === "open") {
    if (id || (operation === "open" && !safeNotebook(args.url))) return {error:"closed"};
    const created = await chrome.tabs.create({windowId:tab.windowId, active:false, url:operation === "home" ? home : args.url});
    id = created.id;
    taskTabs.set(slot,id);
  }
  if (!id) return {error:"closed"};
  async function ready(created) {
    while (Date.now() < deadline - 2000) {
      const owned = await chrome.tabs.get(id);
      if (owned.windowId !== tab.windowId || owned.incognito) return null;
      if (owned.status === "complete" && owned.url) {
        const path = safeNotebook(owned.url);
        if (created && path) return owned.url;
        if (!created && (args.url ? path && path === safeNotebook(args.url) :
            /^https:\/\/(notebook|notebooklm)\.google\.com\/([?#].*)?$/.test(owned.url))) return owned.url;
      }
      await sleep(250);
    }
    return null;
  }
  if (!await ready(false)) return {error:"closed"};
  const run = async () => {
    const [frame] = await chrome.scripting.executeScript({target:{tabId:id}, func:notebookStep, args:[command]});
    return frame?.result || {error:"control"};
  };
  if (operation === "download") return downloadArtifact(command,run);
  if (operation !== "create") return run();
  // A document navigation may end script execution. Never click Create twice.
  const result = await run().catch(() => null);
  if (result?.error) return result;
  const url = await ready(true);
  return url ? {value:new URL(url).origin + safeNotebook(url)} : {error:"closed"};
}
chrome.tabs.onRemoved.addListener(id => {
  for (const [key,value] of taskTabs) if (value === id) taskTabs.delete(key);
});
