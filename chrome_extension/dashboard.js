"use strict";
// Only the exact dashboard document can provide a per-page pairing challenge.
if (location.href === "http://127.0.0.1:8765/" && window === top) {
  const panel = document.getElementById("workspace-panel");
  if (panel && !globalThis.contentFlowBridge) {
    globalThis.contentFlowBridge = true;
    panel.dataset.companionVersion = chrome.runtime.getManifest().version;
    let busy = false, pending = null;
    async function send(action) {
      const session = panel.dataset.session;
      if (!session || !chrome.runtime?.id) return;
      if (busy) {
        if (action !== "check") pending = action;
        return;
      }
      busy = true;
      try {
        const result = await chrome.runtime.sendMessage({session, action});
        if (chrome.runtime?.id && panel.dataset.session === session && !pending)
          panel.dataset.bridge = result?.state || "error";
      } catch {
        if (chrome.runtime?.id && panel.dataset.session === session) panel.dataset.bridge = "error";
      } finally {
        busy = false;
        const next = pending;
        pending = null;
        if (panel.dataset.session !== session) send("check");
        else if (next) send(next);
      }
    }
    panel.dataset.bridge = "installed";
    chrome.runtime.onMessage.addListener((message, sender, reply) => {
      if (sender.id === chrome.runtime.id && message === "paired") {
        reply(true);
        send("check");
      }
    });
    panel.addEventListener("click", event => {
      if (!chrome.runtime?.id || !event.isTrusted || !navigator.userActivation.isActive) return;
      if (event.target.id === "workspace-open") send("open");
      if (event.target.id === "workspace-verify") {
        panel.dataset.bridge = "checking";
        send("verify");
      }
    });
    // A backend response alone cannot authorize browser mutations. Arm one
    // batch from a genuine click in this particular dashboard document.
    document.addEventListener("click", event => {
      if (!chrome.runtime?.id || !event.isTrusted || !navigator.userActivation.isActive || !panel.dataset.session ||
          event.target.disabled || !["quick-start","start"].includes(event.target.id)) return;
      if (event.target.id === "quick-start" && !document.getElementById("quick-approval")?.checked) return;
      chrome.runtime.sendMessage({session:panel.dataset.session,action:"authorize"}).catch(() => {});
    }, true);
    new MutationObserver(() => send("check")).observe(panel, {attributes:true, attributeFilter:["data-session"]});
    document.addEventListener("visibilitychange", () => {
      if (!document.hidden) send("check");
    });
    setInterval(() => send("check"), 4000);
    send("check");
  }
}
