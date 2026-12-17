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
      if (code !== "mismatch" && op.endsWith("Source")) guard();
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
  function fill(el, text, code="prompt") {
    guard();
    el.focus();
    if (el.isContentEditable) el.textContent = text;
    else {
      const proto = el instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
      Object.getOwnPropertyDescriptor(proto,"value").set.call(el,text);
    }
    el.dispatchEvent(new InputEvent("input",{bubbles:true,composed:true,inputType:"insertText",data:text}));
    el.dispatchEvent(new Event("change",{bubbles:true}));
    if (value(el) !== text) fail(code);
  }
  function enter(el) {
    guard();
    for (const type of ["keydown","keyup"]) el.dispatchEvent(new KeyboardEvent(type,
      {key:"Enter",code:"Enter",keyCode:13,which:13,bubbles:true,cancelable:true}));
  }
  // These helpers stay inside notebookStep because Chrome serializes this function.
  let candidates = 0, phase = "locating", expected = "control";
  const enabled = el => !el.matches(":disabled,[aria-disabled=true],[readonly],[aria-readonly=true]");
  function choose(nodes, code) {
    expected = code;
    candidates = nodes.length;
    if (candidates > 1) fail(code);
    return nodes[0];
  }
  const attributes = el => [label(el), el.placeholder, el.title, el.getAttribute("aria-placeholder"),
    el.getAttribute("data-placeholder"), el.getAttribute("aria-label")].filter(Boolean);
  const matches = (el,re) => attributes(el).some(s => re.test(s.trim()));
  const textFields = 'textarea,input:not([type]),input[type=text],input[type=search],input[type=url],[contenteditable=true],[contenteditable=""],[contenteditable=plaintext-only]';
  const value = el => el.isContentEditable ? el.textContent : el.value;
  const searchName = /^(?:search (?:the )?web(?: for (?:new )?sources)?|search for (?:new )?(?:web )?sources|search (?:google )?drive(?: for (?:new )?sources)?)[.…\s]*$/i;
  const regions = 'aside,section,[role=region],[role=complementary],sources-panel,source-panel,notebook-source-panel,notebook-sources';
  function panel() {
    const roots = all(regions).filter(el => el.matches("sources-panel,source-panel,notebook-source-panel,notebook-sources") ||
      /^sources(?:\s*\(\d+\))?$/i.test(label(el)) ||
      named('h1,h2,h3,[role=heading]',/^Sources$/i,el) ||
      named(buttons,/^\+?\s*Add sources?$/i,el));
    const scope = choose(roots.filter(r => !roots.some(other => other !== r && r.contains(other))),"sourcePanel");
    if (scope) return scope;
    // Some releases omit the region role. Require a source-specific field and mode in the same form.
    return choose(all('form,[role=search]').filter(f => all(textFields,f).some(e => matches(e,searchName)) &&
      all(buttons,f).some(e => /^(Web|Drive)$/i.test(label(e)))), "sourcePanel");
  }
  const fields = root => all(textFields,root).filter(el => enabled(el) && matches(el,searchName) &&
    !el.closest('[role=dialog],dialog,[aria-label="Chat" i],chat-panel'));
  function normalized(raw) {
    try {
      const u = new URL(raw);
      if (!/^https?:$/.test(u.protocol) || u.username || u.password) return null;
      return u.origin + u.pathname.replace(/\/$/,"") + u.search;
    } catch { return null; }
  }
  const same = raw => normalized(raw) && normalized(raw) === normalized(a.source);
  const metadata = 'a[href],[data-source-url],[data-original-url],[data-url],[title],[aria-label]';
  function hasURL(el) {
    return [el.href,el.dataset.sourceUrl,el.dataset.originalUrl,el.dataset.url,el.title,
      el.getAttribute("aria-label")?.replace(/^(?:Website|Source|URL)(?: URL)?:\s*/i,"")].some(same);
  }
  const resultRoot = '[role=listbox]:has(a[href]),[data-search-results],.search-results,[role=region][aria-label="Results" i],search-results,[aria-label*="search results" i],source-discovery-results';
  const sourceCard = 'source-card,source-item,[data-source-id],[data-source-url],[data-original-url],.source-card,.source-item';
  const busy = root => all('[aria-busy=true],[role=progressbar],mat-spinner,[data-state=processing]',root).length ||
    /^(?:Searching|Importing|Processing|Adding sources?)\b/im.test(root.innerText);
  function attached(root) {
    if (busy(root) || root.matches('[aria-busy=true]')) return false;
    const found = all(metadata,root).filter(el => hasURL(el) &&
      !el.closest(resultRoot + ',dialog,[role=dialog],form,[role=search],[data-search-result],.search-result,[role=option]') &&
      (el.closest(sourceCard) || el.matches("a[href]") && !/^(?:Search results|Import selected)/im.test(root.innerText)));
    const cards = [...new Set(found.map(el => el.closest(sourceCard) || el))];
    const card = choose(cards,"sourceAttachment");
    if (card && /(?:failed to (?:load|import)|processing failed|source error)/i.test(card.innerText)) fail("sourceAttachment");
    return Boolean(card);
  }
  function webMode(root) {
    const modeName = el => [label(el),el.innerText,el.textContent].find(s =>
      /^(?:Web|(?:Google )?Drive)(?:\s*(?:arrow_drop_down|expand_more|\u25be))?$/i.test(s?.trim()));
    const controls = all(buttons + ',[role=radio],[role=combobox],[role=tab]',root)
      .filter(el => !el.closest('[role=menu],[role=listbox]') &&
        modeName(el));
    const selected = controls.filter(el => el.matches('[aria-checked=true],[aria-selected=true],[aria-pressed=true]'));
    const current = choose(selected.length ? selected : controls,"webMode");
    const web = current && /^Web\b/i.test(modeName(current)?.trim() || label(current)) &&
      !current.matches('[aria-checked=false],[aria-selected=false],[aria-pressed=false]');
    return {current, web, expanded:current?.getAttribute("aria-expanded") === "true", controls};
  }
  async function selectWeb(root) {
    const {current,web,expanded,controls} = webMode(root);
    if (web && !expanded) return;
    if (!current) fail("webMode");
    if (web) click(current);
    else {
      const radio = controls.find(el => /^Web\b/i.test(label(el)) && el.matches('[role=radio],[role=tab],[aria-pressed]'));
      if (radio) click(radio);
      else {
        if (!expanded) click(current);
        const option = await wait(() => {
          const menu = document.getElementById(current.getAttribute("aria-controls")) ||
            choose(all('[role=listbox],[role=menu]'),"webMode");
          return menu && choose(all('[role=option],[role=menuitem],[role=menuitemradio],button',menu)
            .filter(e => /^Web$/i.test(label(e))),"webMode");
        },"webMode");
        click(option);
      }
    }
    await wait(() => {
      const mode = webMode(root);
      return mode.web && !mode.expanded && !all('[role=listbox],[role=menu]').some(m => named('[role=option],[role=menuitem]',/^Web$/i,m));
    },"webMode");
  }
  function arrow(root,field) {
    const owner = field.closest('form,[role=search],source-search,.source-search');
    const group = owner && root.contains(owner) ? owner : root;
    return choose(all(buttons + ',input[type=submit]',group).filter(el =>
      !el.closest('[aria-label="Chat" i],chat-panel') &&
      (matches(el,/^(?:search(?: (?:the )?web| sources)?|submit(?: search)?|start search|run search|search for sources)$/i) ||
       (group !== root || field.parentElement.contains(el)) &&
       (el.matches('[type=submit]') || /^(?:arrow_forward|arrow_upward|search|send)$/i.test(el.innerText.trim())))), "sourceSubmit");
  }
  const siteDialog = () => choose(all('dialog,[role=dialog]').filter(d =>
    /website|web\s*page|paste (?:a )?(?:link|url)/i.test(label(d)+" "+d.innerText)),"website");
  const siteField = d => choose(all(textFields,d).filter(e => enabled(e) &&
    (e.type === "url" || matches(e,/url|website|paste (?:a )?link|https?:\/\//i))),"sourceInput");
  async function website(root) {
    phase = "website";
    const add = named(buttons,/^\+?\s*Add sources?$/i,root);
    if (!siteDialog()) {
      if (!add) fail(expected);
      click(add);
    }
    const dialog = await wait(() => choose(all('dialog,[role=dialog]'),"website"),"website");
    const option = named(buttons,/^(?:Website(?: URLs?)?|Websites|Web page|Paste URLs?)$/i,dialog);
    if (option) click(option);
    return wait(() => { const d = siteDialog(); return d && siteField(d); },"sourceInput");
  }
  async function prepareImport(root) {
    phase = "preparing";
    if (attached(root)) return "observing";
    if (busy(root) || all(resultRoot,root).length) return "processing";
    const add = named(buttons,/^\+?\s*Add sources?$/i,root);
    const until = Math.min(deadline-1000,Date.now()+3500);
    await wait(() => fields(root).length || webMode(root).current || siteDialog() || (add && Date.now()>until),"sourceInput");
    let field;
    if (!siteDialog() && webMode(root).current) {
      await selectWeb(root);
      await wait(() => fields(root).length || (add && Date.now()>until),"sourceInput");
      field = choose(fields(root),"sourceInput");
    }
    if (!field) {
      if (!add && !siteDialog()) fail("webMode");
      field = await website(root);
    }
    if (busy(root) || attached(root)) return "processing";
    fill(field,a.source,"sourceValue");
    if (!field.closest('dialog,[role=dialog]')) {
      const fallbackAt = Date.now()+3000;
      await wait(() => {
        if (busy(root) || attached(root) || all(resultRoot,root).length) return true;
        const submit = arrow(root,field);
        return (submit && enabled(submit)) || (add && Date.now()>fallbackAt);
      },"sourceSubmit");
      if (busy(root) || attached(root) || all(resultRoot,root).length) return "processing";
      const submit = arrow(root,field);
      if (!submit || !enabled(submit)) {
        field = await website(root);
        fill(field,a.source,"sourceValue");
      }
    }
    if (value(field) !== a.source) fail("sourceValue");
    if (!field.closest('dialog,[role=dialog]')) return "web";
    await wait(() => {
      const submit = websiteSubmit(siteDialog());
      return submit && enabled(submit);
    },"sourceSubmit");
    return "website";
  }
  const websiteSubmit = dialog => dialog && choose(all(buttons,dialog).filter(b =>
    /^(?:Insert|Import|Add(?: sources?)?)$/i.test(label(b))),"sourceSubmit");
  async function submitImport(root) {
    phase = "submitting";
    if (attached(root) || busy(root) || all(resultRoot,root).length || ["observing","processing"].includes(a.route)) return;
    const dialog = siteDialog();
    if ((a.route === "website" && !dialog) || (a.route === "web" && dialog)) fail("website");
    if (!dialog && (!webMode(root).web || webMode(root).expanded)) fail("webMode");
    const field = dialog ? siteField(dialog) : choose(fields(root),"sourceInput");
    if (!field || value(field) !== a.source) fail("sourceValue");
    const submit = await wait(() => {
      const el = dialog ? websiteSubmit(dialog) : arrow(root,field);
      return el && enabled(el) && el;
    },"sourceSubmit");
    if (value(field) !== a.source || !visible(field)) fail("sourceValue");
    if (!busy(root) && !attached(root) && !all(resultRoot,root).length) click(submit);
  }
  async function importResult(root) {
    phase = "searching";
    const results = await wait(() => {
      root = panel() || root;
      if (attached(root)) return true;
      if (busy(root)) return false;
      return choose(all(resultRoot + ',dialog,[role=dialog]').filter(r =>
        (root.contains(r) || /search results|select sources/i.test(label(r)+" "+r.innerText)) &&
        !busy(r) && (all("a[href],[data-url],[data-source-url]",r).length || /no results/i.test(r.innerText))),"sourceResults");
    },"sourceAttachment");
    if (results === true) return;
    const rows = all('[role=option],[role=listitem],li,article,[data-search-result],.search-result',results);
    const matching = rows.filter(r => hasURL(r) || all(metadata,r).some(hasURL));
    const row = choose(matching.filter(r => !matching.some(other => r !== other && r.contains(other))),"sourceResults");
    if (!row) fail("sourceResults");
    phase = "importing";
    const checkboxes = 'input[type=checkbox],[role=checkbox]';
    const checked = el => el.checked || el.getAttribute("aria-checked")==="true";
    const target = choose(all(checkboxes,row),"sourceResults");
    if (target) {
      for (const box of all(checkboxes,results)) {
        if (box !== target && checked(box) && !matches(box,/select all/i)) click(box);
      }
      if (!checked(target)) click(target);
      await wait(() => checked(target) && all(checkboxes,results).every(b => b===target || !checked(b) || matches(b,/select all/i)),"sourceResults");
    }
    const button = await wait(() => choose(all(buttons,target ? results : row).filter(b =>
      /^(?:Import(?: selected)?|Add source)(?:\s*\(?1\)?)?$/i.test(label(b)) && enabled(b)),"sourceImport"),"sourceImport");
    if (target && (!checked(target) || !row.contains(target) || all(checkboxes,results).some(b => b!==target && checked(b) && !matches(b,/select all/i)))) fail("sourceResults");
    if (!results.contains(row) || !(hasURL(row) || all(metadata,row).some(hasURL))) fail("sourceResults");
    if (!attached(root) && !busy(root)) click(button);
  }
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
      case "prepareSource": case "submitSource": case "verifySource": {
        if (!normalized(a.source)) fail("sourceValue");
        const root = await wait(panel,"sourcePanel");
        if (op === "prepareSource") return {value:await prepareImport(root)};
        if (op === "submitSource") {
          await submitImport(root);
          await importResult(root);
          break;
        }
        phase = "verifying";
        await wait(() => { const current = panel(); return current && attached(current); },"sourceAttachment");
        guard();
        return {value:"verified"};
      }
      case "hasVideo":
        await wait(() => named(regions,/^Studio$/i),"studio");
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
          const studio = await wait(() => named(regions,/^Studio$/i),"studio");
          click(await wait(() => choose(all(buttons,studio).filter(b =>
            matches(b,/^(?:Customi[sz]e|Edit) Video Overview$/i) ||
            (matches(b,/^(?:Customi[sz]e|Edit)$/i) && b.closest('[aria-label="Video Overview" i]'))),"studio"),"studio"));
        }
        const panel = await wait(dialog,"studio");
        const short = await wait(() => choose(all('[role="radio"],input[type="radio"],button[aria-pressed]',panel)
          .filter(e => /^Short(?:\s*\n|$)/i.test(label(e))),"short"),"short");
        const selected = () => short.checked || short.matches('[aria-checked=true],[aria-pressed=true]');
        if (op === "prepareShort" && !selected()) click(short);
        await wait(selected,"short");
        const topic = await wait(() => choose(all(textFields,panel).filter(e =>
          matches(e,/^(?:Customi[sz]ed topic|Custom instructions|What should the AI hosts focus on.*)$/i)),"prompt"),"prompt");
        if (op === "prepareShort") fill(topic,a.prompt);
        if (!selected() || value(topic) !== a.prompt) fail("prompt");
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
    if (["sourcePanel","sourceInput","sourceValue","sourceSubmit","sourceResults","sourceAttachment","sourceImport","webMode","website","studio","short","prompt"].includes(error.message))
      return {error:error.message, candidates, phase};
    return {...(limit && {limit}), error:["closed","control","source","video","prompt","download","mismatch","capacity","quota","weekly","general","restricted"]
      .includes(error.message) ? error.message : "control"};
  }
}
