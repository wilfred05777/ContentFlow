"use strict";
// Serialized into the isolated world of a Companion-owned Notebook tab. Only
// these operations are accepted. Never execute code supplied by the dashboard.
async function notebookStep(command) {
  const {operation: op, args: a, email} = command;
  const visible = el => el.checkVisibility({opacityProperty:true, visibilityProperty:true}) &&
    el.getClientRects().length && !el.closest('[aria-hidden="true"],[hidden]');
  const all = (selector, root=document) => [...root.querySelectorAll(selector)].filter(visible);
  const label = el => (el.getAttribute("aria-label") ||
    (el.getAttribute("aria-labelledby") || "").split(/\s+/).map(id => document.getElementById(id)?.innerText || "").join(" ").trim() ||
    el.labels?.[0]?.innerText || el.innerText || el.title || el.placeholder || "").trim();
  const buttons = 'button,[role="button"]';
  const one = items => items.length === 1 ? items[0] : null;
  const named = (selector, regex, root) => one(all(selector,root).filter(el => regex.test(label(el))));
  const fail = code => { throw new Error(code); };
  const deadline = Math.min(command.deadline - 1500, Date.now() + 25000);
  let limit = "";
  function guard() {
    if (Date.now() > deadline) fail("control");
    if (!["https://notebook.google.com","https://notebooklm.google.com"].includes(location.origin) ||
        location.pathname.replace(/\/$/,"") !== (a.url ? new URL(a.url).pathname.replace(/\/$/,"") : "")) fail("closed");
    const text = document.body?.innerText || "";
    if (/maximum number of notebooks|notebook limit reached/i.test(text)) fail("capacity");
    const writing = !["open","video","download"].includes(op);
    const notice = text.match(/(?:weekly (?:AI )?(?:usage )?|AI usage |video (?:overview|generation) )(?:quota|limit) (?:has been )?reached|(?:reached|exceeded) (?:your|the) (?:daily )?(?:limit|quota) for video/i);
    const reset = text.match(/(?:resets?|try again)(?: at| on)?\s+\d{4}-\d\d-\d\d[T ]\d\d:\d\d(?::\d\d)?(?:Z|[+-]\d\d:\d\d)/i);
    if (notice) limit = notice[0] + (reset ? " " + reset[0] : "");
    if (writing && /weekly (AI )?(usage )?(limit|quota) (has been )?reached/i.test(text)) fail("weekly");
    if (writing && /AI usage (limit|quota) (has been )?reached/i.test(text)) fail("general");
    if (writing && /video (overview|generation) (quota|limit) (has been )?reached|(?:reached|exceeded) (your|the) (daily )?(limit|quota) for video/i.test(text)) fail("quota");
    if (/access denied|account is restricted|verify (that )?you.re human/i.test(text)) fail("restricted");
    const account = named(buttons + ',a,[role="link"]', /^Google Account(?:\s|:)/i);
    const matches = account && label(account).match(/[\w.!#$%&'*+/=?^_`{|}~-]+@[\w.-]+\.[a-z]{2,}/ig);
    if (matches?.length !== 1 || matches[0].toLowerCase() !== email.toLowerCase()) fail("mismatch");
  }
  async function wait(find, code="control") {
    while (Date.now() < deadline) {
      const value = find();
      if (value) return value;
      await new Promise(resolve => setTimeout(resolve,250));
    }
    fail(code);
  }
  const click = el => {
    guard();
    if (!el || !visible(el) || el.matches(':disabled,[aria-disabled=true]')) fail("control");
    el.click();
  };
  function fill(el, text) {
    guard();
    const proto = el instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
    Object.getOwnPropertyDescriptor(proto,"value").set.call(el,text);
    el.dispatchEvent(new Event("input",{bubbles:true}));
    if (el.value !== text) fail("prompt");
  }
  function enter(el) {
    guard();
    for (const type of ["keydown","keyup"]) el.dispatchEvent(new KeyboardEvent(type,
      {key:"Enter",code:"Enter",keyCode:13,which:13,bubbles:true,cancelable:true}));
  }
  const source = () => named("input,textarea",/^Search the web for new sources$/i);
  const dialog = () => named('dialog,[role="dialog"]',/Video Overview/i);
  const cards = () => all('artifact-library-item,article,[role="article"],li,[role="listitem"],[role="row"]')
    .filter(el => !el.parentElement.closest("artifact-library-item") && !el.querySelector("artifact-library-item") &&
      (/\bVideo Overview\b/i.test(el.innerText) || /video overview/i.test(label(el)) ||
       (a.title && el.matches("artifact-library-item") && el.innerText.split("\n").some(t => t.trim() === a.title))));
  const exact = el => el.innerText.split("\n").some(t => t.trim() === a.title);
  try {
    await wait(() => named(buttons + ',a,[role="link"]', /^Google Account(?:\s|:)/i), "mismatch");
    guard();
    switch (op) {
      case "home": case "open": case "check": break;
      case "create":
        click(await wait(() => named(buttons,/^(create (a |new )?notebook|create new|new notebook)\s*\+?$/i)));
        break;
      case "prepareSource": {
        const mode = await wait(() => named(buttons + ',[role="radio"]',/^Web$/i));
        click(mode);
        fill(await wait(source),a.source);
        break;
      }
      case "submitSource": {
        const field = source();
        if (field?.value !== a.source) fail("source");
        enter(field);
        break;
      }
      case "verifySource":
        await wait(() => {
          const panel = named('aside,[role="region"],[role="complementary"],section',/^Sources$/i);
          return panel && one(all("a[href]",panel).filter(el => el.href === a.source && el.innerText.trim()));
        },"source");
        guard();
        return {value:"verified"};
      case "hasVideo":
        await wait(() => named('aside,[role="region"],[role="complementary"],section',/^Studio$/i));
        return {value:cards().length ? "yes" : "no"};
      case "rename": {
        const title = await wait(() => named("input,textarea",/^Notebook title$/i));
        if (!title.value.startsWith(a.prefix+"-")) {
          fill(title,title.value.trim() ? a.prefix+"-"+title.value.trim() : a.prefix);
          enter(title);
        }
        break;
      }
      case "prepareShort": case "generateLater": case "generate": {
        if (op === "prepareShort") {
          if (cards().length) fail("video");
          const studio = await wait(() => named('aside,[role="region"],[role="complementary"],section',/^Studio$/i));
          click(await wait(() => named(buttons,/^Customi[sz]e Video Overview$/i,studio)));
        }
        const panel = await wait(dialog);
        const short = await wait(() => named('[role="radio"],input[type="radio"]',/^Short$/i,panel));
        if (op === "prepareShort") click(short);
        const topic = await wait(() => named("input,textarea",/^Customi[sz]ed topic$/i,panel));
        if (op === "prepareShort") fill(topic,a.prompt);
        if (!(short.checked || short.getAttribute("aria-checked") === "true") || topic.value !== a.prompt) fail("prompt");
        if (op === "generate" || op === "generateLater") {
          if (cards().length) fail("video");
          click(named(buttons,op === "generateLater" ? /^Generate later$/i : /^Generate$/i,panel));
        }
        break;
      }
      case "video": {
        const rows = cards().filter(row => !a.title || exact(row));
        if (rows.length > 1 || /generation failed|failed to generate/i.test(rows[0]?.innerText || "")) fail("video");
        const row = rows[0];
        if (!row || /^(Generating|Processing|In progress|Queued)/im.test(row.innerText)) return {value:"", ...(limit && {limit})};
        const title = a.title || one(all('h1,h2,h3,h4,h5,h6,[role="heading"]',row)
          .map(el => el.innerText.trim()).filter(t => t && !/^Video Overview$/i.test(t)));
        return {...(limit && {limit}), value:title && all(buttons,row).some(el => /^(Play|Download|More)( video( overview)?| options| actions)?$/i.test(label(el)) ||
          el.getAttribute("aria-haspopup") === "menu") ? title : ""};
      }
      case "download": {
        const row = one(cards().filter(exact));
        if (!row || all('[role="menu"],[role="menuitem"]').length) fail("download");
        const options = one(all(buttons,row).filter(el =>
          /^(More( options| actions)?|(Video|Artifact) options|Options)$/i.test(label(el)) ||
          ["menu","true"].includes(el.getAttribute("aria-haspopup"))));
        click(options);
        const items = await wait(() => {
          const choices = all('[role="menuitem"]');
          return choices.length && choices;
        },"download");
        const owner = options.getAttribute("aria-controls");
        if (all('[role="menu"]').length > 1 || one(cards().filter(exact)) !== row ||
            (owner && !items.every(el => document.getElementById(owner)?.contains(el)))) fail("download");
        const action = one(items.filter(el => /^Download( video( overview)?| MP4)?$/i.test(label(el))));
        if (!action) fail("download");
        click(action);
        break;
      }
      default: fail("control");
    }
    return {value:"ok"};
  } catch (error) {
    return {...(limit && {limit}), error:["closed","control","source","video","prompt","download","mismatch","capacity","quota","weekly","general","restricted"]
      .includes(error.message) ? error.message : "control"};
  }
}
