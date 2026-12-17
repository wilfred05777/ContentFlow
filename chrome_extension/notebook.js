"use strict";
// Serialized into the isolated world of a Companion-owned Notebook tab. Only
// these operations are accepted. Never execute code supplied by the dashboard.
async function notebookStep(command) {
  const {operation: op, args: a, email} = command;
  // Modal overlays commonly mask the application shell from screen readers.
  // Keep inspecting the rendered account, Sources and Studio behind the dialog.
  const stages = [];
  const mark = name => { if (!stages.includes(name)) stages.push(name); };
  const report = result => command.trace && stages.length ? {...result, stages} : result;
  const visible = el => el.checkVisibility({opacityProperty:true, visibilityProperty:true}) &&
    el.getClientRects().length && !el.closest('[hidden]') &&
    (!el.closest('[aria-hidden="true"]') ||
      (el.closest('[aria-hidden="true"]').contains(document.querySelector('studio-panel,notebook-studio,[aria-label="Studio" i]')) &&
       document.querySelector('dialog[open],[role=dialog][aria-modal=true]')));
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
      if (code !== "mismatch") guard();
      const value = find();
      if (value) return value;
      await new Promise(resolve => setTimeout(resolve,250));
    }
    fail(code);
  }
  const click = el => {
    guard();
    if (!el || !visible(el) || el.matches(':disabled,[aria-disabled=true]')) fail(expected);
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
  const regions = 'source-guide,source-viewer,[data-source-guide],aside,section,[role=region],[role=complementary],sources-panel,source-panel,notebook-source-panel,notebook-sources';
  function panel() {
    const roots = all(regions).filter(el => !el.closest('dialog,[role=dialog]') && (el.matches("source-guide,source-viewer,[data-source-guide],sources-panel,source-panel,notebook-source-panel,notebook-sources") ||
      /^sources(?:\s*\(\d+\))?$/i.test(label(el)) ||
      named('h1,h2,h3,[role=heading]',/^(Sources|Source guide)$/i,el) ||
      named(buttons,/^\+?\s*Add sources?$/i,el)));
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
  const metadata = 'a[href],[data-source-url],[data-original-url],[data-url],[data-website-url],[title],[aria-label],[aria-description],[data-tooltip],[mattooltip]';
  function hasURL(el) {
    const descriptions = [el.getAttribute("aria-description"),el.dataset.tooltip,el.getAttribute("mattooltip"),
      el.getAttribute("aria-label"),el.title].filter(Boolean);
    return descriptions.some(s => same(s.replace(/^(?:Open (?:original )?(?:source|website)|Website|Source|URL)(?: URL)?:\s*/i,""))) ||
      [el.href,el.dataset.websiteUrl,el.dataset.sourceUrl,el.dataset.originalUrl,el.dataset.url,el.title,
      el.getAttribute("aria-label")?.replace(/^(?:Website|Source|URL)(?: URL)?:\s*/i,"")].some(same);
  }
  const resultRoot = '[role=listbox]:has(a[href]),[data-search-results],.search-results,[role=region][aria-label="Results" i],search-results,[aria-label*="search results" i],source-discovery-results';
  const sourceRow = 'source-card,source-item,source-row,source-list-item,source-component,source-list-entry,.single-source-container,[role=listitem],li,[data-source-id],.source-card,.source-item,.source-list-item';
  const sourceCard = sourceRow + ',[data-source-url],[data-original-url],[data-website-url]';
  const busy = root => all('[aria-busy=true],[role=progressbar],mat-spinner,[data-state=processing]',root).length ||
    /^(?:Searching|Importing|Processing|Adding sources?)\b/im.test(root.innerText);
  const excluded = resultRoot + ',form,[role=search],[role=option],[data-search-result],.search-result,dialog,[role=dialog]';
  const registered = root => all(sourceRow,root).filter(row => !row.closest(excluded) &&
    (!row.matches('li,[role=listitem]') || row.matches('[data-source-id],[data-source-url]') ||
      row.querySelector('input[type=checkbox],[role=checkbox],[data-source-title],.source-title,button[title]')) &&
    !row.closest('article,[data-source-content],source-content') &&
    !row.querySelector('source-item,source-card,source-list-item'));
  const guideOpen = root => root.matches('source-guide,[data-source-guide]') ||
    !!named('h1,h2,h3,h4,[role=heading],button,summary,span',/^Source guide$/i,root);
  function originalLinks(root) {
    return [root,...all('[data-original-url],[data-website-url],[data-source-url],a[href],button[title]',root)]
      .filter(el => !el.closest('article,[data-source-content],source-content,.source-content,[data-source-summary]') &&
        (el === root || !el.matches('a,button') || described(el,/^(?:open |view )?(?:original|website|source URL|visit website)/i) ||
          el.closest('header,[data-source-header]')));
  }
  // A registered row can be replaced by the detail view. Only bridge that
  // change when the approved URL and a stable source ID were seen together.
  let registeredId = a.registeredSourceId || "";
  function guideIdentity(root) {
    const links = originalLinks(root);
    if (links.some(el => [el.dataset.originalUrl,el.dataset.websiteUrl,el.dataset.sourceUrl,
        el.matches('a[href]') ? el.href : null].some(url => url && !same(url)))) return false;
    return links.some(hasURL) || Boolean(registeredId && root.dataset.sourceId === registeredId);
  }
  function guideReady(root) {
    if (!guideOpen(root) || busy(root) || root.matches('[aria-busy=true]')) return false;
    if (!guideIdentity(root)) return false;
    const populated = selector => all(selector,root).some(el => el.innerText.trim() &&
      !/^Source guide$/i.test(el.innerText.trim()) &&
      (!el.matches('p') || !el.closest('article,source-content,[data-source-content],.source-content')));
    return populated('h1,h2,h3,[role=heading],[data-source-title],.source-title') &&
      populated('[data-source-summary],source-summary,.source-summary,[aria-label="Source summary" i],p') &&
      populated('article,source-content,[data-source-content],.source-content,[aria-label="Source content" i]') &&
      !/^(?:Generating summary|Loading source|Summarizing)\b/im.test(root.innerText);
  }
  const titleSelector = '[title][tabindex],span[title],[data-source-title],.source-title,.source-name,.single-source-title,source-title,[role=heading],h3,h4,[aria-controls],button,[role=button]';
  function sourceTitle(row) {
    const titles = all(titleSelector,row).filter(el => enabled(el) &&
      !el.closest('a[href],label,[role=menu],[aria-haspopup=menu],[role=checkbox],[role=switch],input,article') &&
      !el.querySelector('input,[role=checkbox],[role=menu]') &&
      (label(el) || el.title) && !attributes(el).some(t =>
        /^(?:more\b|options\b|menu\b|add sources?|create note|select\b|deselect\b|source options|delete\b|remove\b|show source details|open source guide|view source details|open original|settings\b|edit\b|more_vert)/i.test(t)));
    const explicit = titles.filter(el => el.matches('[data-source-title],.source-title,.source-name,.single-source-title,source-title'));
    return choose(explicit.length ? explicit : titles.filter(el => !titles.some(t => t !== el && el.contains(t))),"sourceTitle");
  }
  async function inspectSource() {
    let opened = false, details = false, selectedId = "";
    await wait(() => {
      const root = panel();
      if (!root || busy(root)) return false;
      if (guideOpen(root)) {
        mark("source_guide_opened");
        if (!guideIdentity(root)) { expected = "guideIdentity"; return false; }
        expected = "guideContent";
        return guideReady(root);
      }
      if (opened) { expected = "sourceGuide"; return false; }
      const card = attached(root);
      const rows = registered(root);
      const row = card || one(rows);
      if (!row || row.matches('[aria-busy=true],[data-state=processing]') || busy(row)) return false;
      const title = sourceTitle(row);
      if (title && !dialog()) {
        if (!card && [row,...all(metadata,row)].some(el =>
            [el.dataset.sourceUrl,el.dataset.originalUrl,el.dataset.websiteUrl,el.href].some(normalized))) fail("guideIdentity");
        // The guide can replace the checked row. Carry selection only across
        // the same stable source ID, after confirming the guide's original URL.
        if (card && /^[a-z0-9_-]{1,128}$/i.test(row.dataset.sourceId || "")) registeredId = row.dataset.sourceId;
        const box = one(all(toggles,row));
        if (rows.length === 1 && selected(box || row) && !box?.indeterminate &&
            /^[a-z0-9_-]{1,128}$/i.test(row.dataset.sourceId || "")) selectedId = row.dataset.sourceId;
        mark("source_title_found");
        click(title);
        mark("source_title_clicked");
        opened = true;
        expected = "sourceGuide";
        return false;
      }
      if (card && (dialog() || card.matches("a[href]") || card.querySelector("a[href]") ||
          details || !card.querySelector(titleSelector))) return true;
      if (!details) details = exposeSource(root);
      expected = details ? "sourceAttachment" : "sourceTitle";
      return false;
    },"sourceAttachment").catch(error => {
      if (error.message === "sourceAttachment" && ["sourceTitle","sourceGuide","guideIdentity","guideContent"].includes(expected)) fail(expected);
      throw error;
    });
    const current = panel();
    if (!current) fail("sourcePanel");
    if (!guideReady(current)) {
      if (!attached(current)) fail("sourceAttachment");
      return "verified";
    }
    if (current.dataset.sourceId !== selectedId) selectedId = "";
    if (current.dataset.sourceId !== registeredId) registeredId = "";
    return selectedId || registeredId ? ["verified",selectedId,registeredId].join(":") : "verified";
  }
  function attached(root) {
    if (guideOpen(root)) return guideReady(root) && root;
    if (busy(root) || root.matches('[aria-busy=true]')) return false;
    const found = all(metadata,root).filter(el => hasURL(el) &&
      !el.closest(resultRoot + ',dialog,[role=dialog],form,[role=search],[data-search-result],.search-result,[role=option]') &&
      (el.closest(sourceCard) || el.matches("a[href]") && !/^(?:Search results|Import selected)/im.test(root.innerText)));
    // A registered row can expose its website only on a hover-only link.
    for (const row of registered(root)) {
      if (row.closest(resultRoot + ',dialog,[role=dialog],form,[role=search],[data-search-result],.search-result,[role=option]')) continue;
      if ([...row.querySelectorAll(metadata)].some(el => hasURL(el) &&
          !el.closest(resultRoot + ',form,[role=search],[role=option],[data-search-result],.search-result'))) found.push(row);
    }
    const cards = [...new Set(found.map(el => el.closest(sourceRow) || el.closest(sourceCard) || el))];
    const card = choose(cards,"sourceAttachment");
    if (card && (card.matches('[aria-busy=true],[data-state=processing]') || busy(card))) return false;
    if (card && /(?:failed to (?:load|import)|processing failed|source error)/i.test(card.innerText)) fail("sourceAttachment");
    return card;
  }
  const toggles = 'input[type=checkbox],[role=checkbox],[role=switch]';
  const selected = el => !!el && !el.indeterminate && (el.checked === true || el.matches(
    '[aria-checked=true],[aria-pressed=true],[aria-selected=true],[data-selected=true],[data-state=checked],[data-state=selected]'));
  function sourceSelection(allowChange) {
    const root = panel();
    const card = root && attached(root);
    if (!card) fail("sourceAttachment");
    const control = choose(all(toggles,card).filter(el => !el.closest("article,[data-source-content]")),"sourceSelection") ||
      (card.matches('[aria-selected],[aria-checked],[data-selected]') ? card : null);
    const single = one(all(sourceRow,root).filter(el => !el.closest(resultRoot)));
    const selectAll = single === card && named(toggles,/^Select all sources$/i,root);
    const carried = a.selectedSourceId && guideReady(card) && card.dataset.sourceId === a.selectedSourceId;
    if (!control && !carried && !(selectAll && selected(selectAll) && !selectAll.indeterminate)) fail("sourceSelection");
    if (all(toggles,root).some(el => !card.contains(el) && selected(el) &&
        !matches(el,/^select all/i) && !el.closest(resultRoot))) fail("sourceSelection");
    if (all(sourceRow,root).some(el => el !== card && !card.contains(el) && selected(el))) fail("sourceSelection");
    // Some dialog versions expose a separate source picker. Reject a
    // conflicting selection even when the main Sources panel still matches.
    const modal = dialog();
    if (modal) {
      for (const group of all('[aria-label="Sources" i],fieldset',modal)) {
        if (!matches(group,/^Sources$/i) && !named('legend',/^Sources$/i,group)) continue;
        const boxes = all(toggles,group).filter(el => !matches(el,/^Select all/i));
        if (!boxes.length) continue;
        const chosen = one(boxes.filter(selected));
        const row = chosen?.closest(sourceCard + ',label,li,[role=listitem]') || chosen;
        if (!row || !(hasURL(row) || all(metadata,row).some(hasURL))) fail("sourceSelection");
      }
    }
    if (!control) return true;
    if (!selected(control) && allowChange && enabled(control) && control.matches(toggles)) click(control);
    return selected(control);
  }
  function exposeSource(root) {
    const rows = registered(root);
    const row = one(rows);
    if (!row || busy(root)) return;
    const details = named(buttons,/^(?:show |view |open )?source (?:details|guide|information)$/i,row);
    if (details && details.getAttribute("aria-expanded") === "false" && enabled(details)) {
      click(details);
      return true;
    }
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
    if (attached(root) || registered(root).length || guideOpen(root)) return "observing";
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
    if (!busy(root) && !attached(root) && !all(resultRoot,root).length) {
      click(submit);
      if (!dialog) mark("web_search_submitted");
    }
  }
  async function importResult(root) {
    phase = "searching";
    const results = await wait(() => {
      root = panel() || root;
      if (attached(root) || registered(root).length || guideOpen(root)) return true;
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
  const headings = 'h1,h2,h3,h4,h5,h6,[role=heading]';
  const studioRoot = () => {
    const roots = all(regions + ",studio-panel,notebook-studio").filter(el =>
      matches(el,/^Studio$/i) || named(headings,/^Studio$/i,el));
    return choose(roots.filter(r => !roots.some(o => o !== r && r.contains(o))),"studio");
  };
  const dialogName = /^(?:Customi[sz]e\s+)?Video Overview$/i;
  const dialog = () => choose(all('dialog,[role=dialog],[role=alertdialog]').filter(el => {
    const titles = all(headings,el);
    return titles.length ? titles.some(t => dialogName.test(label(t))) : matches(el,dialogName);
  }),"dialog");
  const description = el => [el.getAttribute("aria-description"),el.getAttribute("mattooltip"),
    ...(el.getAttribute("aria-describedby") || "").split(/\s+/).map(id => document.getElementById(id)?.textContent)]
    .filter(Boolean).map(s => s.trim());
  const described = (el,re) => matches(el,re) || description(el).some(s => re.test(s));
  const tileName = /^Video Overview(?:\s+New)?$/i;
  const tileSelector = '[aria-label="Video Overview" i],studio-tile,artifact-type-card,[data-artifact-type],article,li,[role=group]';
  function videoTile(el) {
    return matches(el,tileName) || all(headings + ',span',el).some(h => tileName.test(label(h)));
  }
  async function openCustomization() {
    if (dialog()) return;
    const studio = await wait(studioRoot,"studio");
    const hovered = new WeakSet();
    const control = await wait(() => {
      for (const el of all(tileSelector + "," + buttons,studio).filter(videoTile)) {
        if (hovered.has(el)) continue;
        hovered.add(el);
        for (const type of ["pointerover","mouseover","mouseenter"])
          el.dispatchEvent(new MouseEvent(type,{bubbles:true}));
      }
      const edit = choose(all(buttons,studio).filter(b => {
        if (!enabled(b) || b.closest('artifact-library-item') || matches(b,/^(Generate|Create)\b/i)) return false;
        if (described(b,/^(?:Customi[sz]e|Edit) (?:the )?Video Overview(?: settings)?$/i)) return true;
        const tile = b.closest(tileSelector);
        return tile && tile !== studio && videoTile(tile) && described(b,/^(?:Customi[sz]e|Edit)(?: settings)?$/i);
      }),"customize");
      if (edit) return edit;
      // A standalone tile opens customization in the guide-based layout.
      // Never fall back to the primary action on a split generate/edit tile.
      return choose(all(buttons,studio).filter(b => {
        if (!enabled(b) || !matches(b,tileName) || b.closest('artifact-library-item') ||
            [...attributes(b),...description(b)].some(t => /generate|create|default/i.test(t))) return false;
        const group = b.closest('studio-tile,artifact-type-card,[role=group],article,li');
        if (group && group.querySelectorAll(buttons).length > 1) return false;
        return b.getAttribute("aria-haspopup") === "dialog" ||
          (panel() && guideReady(panel()) && !b.hasAttribute("aria-haspopup"));
      }),"customize");
    },"customize");
    mark("video_overview_found");
    if (cards().length) fail("existingVideo");
    click(control);
    mark("video_overview_clicked");
  }
  const formats = '[role=radio],input[type=radio],[role=option],[role=tab],button,[role=button],[aria-checked],[aria-selected],[aria-pressed],[data-selected],[data-state]';
  function shortCard(root) {
    const options = all(formats,root).filter(el => described(el,/^(?:New\s+)?Short\b/i));
    return choose(options.filter(el => !options.some(o => o !== el && el.contains(o))),"short");
  }
  const topicField = root => choose(all(textFields,root).filter(el => enabled(el) &&
    described(el,/^(?:Describe your own|Custom topic|Customi[sz]ed? topic|Custom instructions|What should (?:the video|the AI hosts) focus on.*)[.?\u2026\s]*$/i)),"topic");
  const customFocus = root => choose(all(formats,root).filter(el =>
    described(el,/^Custom(?:i[sz]ed?)? topic\b/i) && !el.matches(textFields)),"focus");
  function focusActive(root) {
    const focus = customFocus(root);
    if (!focus) return !all('[role=radiogroup],[role=group],fieldset',root).some(group =>
      /focus on|custom topic/i.test(label(group)) && all(formats,group).some(selected));
    const group = focus.closest('[role=radiogroup],[role=listbox],fieldset,[role=group]');
    return selected(focus) && (!group || !all(formats,group).some(el =>
      el !== focus && !focus.contains(el) && !el.contains(focus) && selected(el)));
  }
  async function activateFocus(root, prepare) {
    const option = customFocus(root);
    if (prepare && option && !selected(option) && enabled(option)) click(option);
    await wait(() => focusActive(root),"focus");
  }
  const languageControl = root => choose(all('select,[role=combobox],button[aria-haspopup=listbox]',root)
    .filter(el => described(el,/^(?:Choose |Video )?language\b/i) || /^(?:Choose |Video )?language\b/i.test(el.labels?.[0]?.innerText || "")),"language");
  const english = s => /^English(?:\s*\([^)]*\))?$/i.test(s.trim());
  const languageMatches = s => a.language === "English" ? english(s) : s.trim() === a.language;
  const rightLanguage = el => el && (el.tagName === "SELECT" ?
    languageMatches(el.selectedOptions[0]?.text || "") :
    [el.innerText,el.value,el.getAttribute("aria-valuetext"),label(el)].filter(Boolean)
      .some(s => languageMatches(s.replace(/^(?:Choose )?language:?\s*/i,""))));
  async function configure(root, prepare) {
    if (a.language) {
      const lang = await wait(() => languageControl(root),"language");
      if (prepare && !rightLanguage(lang)) {
        if (lang.tagName === "SELECT") {
          const option = choose([...lang.options].filter(o => !o.disabled && languageMatches(o.text)),"language");
          if (!option || !enabled(lang)) fail("language");
          guard();
          lang.value = option.value;
          for (const type of ["input","change"]) lang.dispatchEvent(new Event(type,{bubbles:true}));
        } else {
          click(lang);
          const id = lang.getAttribute("aria-controls");
          const option = await wait(() => choose(all('[role=option]',id ? document.getElementById(id) || root : root)
            .filter(o => languageMatches(label(o))),"language"),"language");
          click(option);
        }
      }
      await wait(() => rightLanguage(languageControl(root)),"language");
    }
    const notes = () => choose(all(toggles + ',button[aria-pressed]',root)
      .filter(el => described(el,/^Review producer notes\b/i)),"producerNotes");
    const toggle = notes();
    if (!toggle && /Review producer notes/i.test(root.innerText)) fail("producerNotes");
    if (toggle && selected(toggle) && prepare) click(toggle);
    if (toggle) await wait(() => {
      const current = notes();
      return current && !selected(current) && (current.type === "checkbox" && !current.indeterminate ||
        current.matches('[aria-checked=false],[aria-pressed=false]'));
    },"producerNotes");
  }
  function generateControl(root,later) {
    const code = later ? "generateLater" : "generate";
    const primary = choose(all(buttons,root).filter(b =>
      (later ? /^Generate later$/i : /^Generate now$/i).test(label(b)) &&
      (later || ![...attributes(b),b.innerText,...description(b)].some(s => /generate later/i.test(s)))),code);
    const button = primary || (!later && choose(all(buttons,root).filter(b => /^Generate$/i.test(label(b)) &&
      ![...attributes(b),b.innerText,...description(b)].some(s => /later/i.test(s))),code));
    return button && enabled(button) && button;
  }
  const cards = () => all('artifact-library-item,article,[role="article"],li,[role="listitem"],[role="row"]')
    .filter(el => !el.closest('dialog,[role=dialog],source-guide,source-viewer,[data-source-guide],[aria-label="Sources" i]') &&
      !(el.closest('studio-panel,notebook-studio,[aria-label="Studio" i]') &&
        !el.matches('artifact-library-item') && all(buttons,el).some(b => matches(b,tileName))) &&
      !all(buttons,el).some(b => described(b,/^(?:Customi[sz]e|Edit)(?: Video Overview)?$/i) && !el.matches("artifact-library-item")) &&
      !el.parentElement.closest("artifact-library-item") && !el.querySelector("artifact-library-item") &&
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
        const verified = await inspectSource();
        guard();
        return report({value:verified});
      }
      case "hasVideo":
        await wait(studioRoot,"studio");
        return {value:cards().length ? "yes" : "no"};
      case "rename": {
        const title = named("input,textarea",/^Notebook title$/i);
        if (!title || !enabled(title) || dialog()) break;
        if (!title.value.startsWith(a.prefix+"-")) {
          fill(title,title.value.trim() ? a.prefix+"-"+title.value.trim() : a.prefix);
          enter(title);
        }
        break;
      }
      case "prepareShort": case "generateLater": case "generate": {
        const prepare = op === "prepareShort", later = Boolean(a.later);
        if (!prepare && later !== (op === "generateLater")) fail("generateLater");
        if (!a.prompt || !normalized(a.source)) fail("prompt");
        if (cards().length) fail("existingVideo");
        phase = "verifying";
        if (!sourceSelection(prepare)) await wait(() => sourceSelection(false),"sourceSelection");
        phase = "customizing";
        if (prepare) await openCustomization();
        const root = await wait(dialog,"dialog");
        if (prepare) mark("customization_opened");
        phase = "format";
        const short = await wait(() => shortCard(root),"short");
        if (prepare && !selected(short)) click(short);
        await wait(() => selected(shortCard(root)),"short");
        if (prepare) mark("short_selected");
        await configure(root,prepare);
        phase = "topic";
        await activateFocus(root,prepare);
        let topic = await wait(() => topicField(root),"topic");
        if (prepare) mark("custom_topic_found");
        if (prepare && value(topic) !== a.prompt) fill(topic,a.prompt,"promptChanged");
        if (value(topic) !== a.prompt) fail("promptChanged");
        if (prepare) mark("prompt_inserted");
        phase = "generation";
        let button = await wait(() => generateControl(root,later),later ? "generateLater" : "generate");
        // A late suggestions response can replace the field or select a preset.
        // Repair once during preparation only. Submission always rechecks.
        if (prepare && (!focusActive(root) || topicField(root) !== topic || value(topic) !== a.prompt)) {
          await activateFocus(root,true);
          topic = await wait(() => topicField(root),"topic");
          if (value(topic) !== a.prompt) fill(topic,a.prompt,"promptChanged");
          button = await wait(() => generateControl(root,later),later ? "generateLater" : "generate");
        }
        await configure(root,false);
        guard();
        if (dialog() !== root || !root.isConnected) fail("dialog");
        if (!selected(shortCard(root)) || all(formats,root).some(e =>
          matches(e,/^(Explainer|Cinematic)\b/i) && selected(e))) fail("short");
        if (!focusActive(root)) fail("focus");
        if (topicField(root) !== topic || value(topic) !== a.prompt) fail("promptChanged");
        if (prepare) mark("prompt_verified");
        if (!sourceSelection(false)) fail("sourceSelection");
        if (!studioRoot()) fail("studio");
        if (cards().length) fail("existingVideo");
        if (button !== generateControl(root,later)) fail(later ? "generateLater" : "generate");
        if (prepare) mark(later ? "generate_later_available" : "generate_now_available");
        else click(button);
        break;
      }
      case "video": {
        const rows = cards().filter(row => !a.title || exact(row));
        if (rows.length > 1 || /generation failed|failed to generate/i.test(rows[0]?.innerText || "")) fail("video");
        const row = rows[0];
        if (!row && limit) return {error:/weekly/i.test(limit) ? "weekly" : /AI usage/i.test(limit) ? "general" : "quota",limit};
        if (!row) return {value:""};
        if (/^(Generating|Processing|In progress|Queued)/im.test(row.innerText) || busy(row))
          return {value:"", generating:true, ...(limit && {limit})};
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
    return report({value:"ok"});
  } catch (error) {
    if (["sourceTitle","sourceGuide","guideIdentity","guideContent","focus","sourcePanel","sourceInput","sourceValue","sourceSubmit","sourceResults","sourceAttachment","sourceImport","webMode","website","studio","short","prompt",
         "sourceSelection","customize","dialog","topic","producerNotes","language","generate","generateLater","promptChanged","existingVideo"].includes(error.message))
      return report({error:error.message, candidates, phase});
    return report({...(limit && {limit}), error:["closed","control","source","video","prompt","download","mismatch","capacity","quota","weekly","general","restricted"]
      .includes(error.message) ? error.message : "control"});
  }
}
