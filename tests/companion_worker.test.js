"use strict";
// Run with node --test tests/companion_worker.test.js. No Chrome or Google access.
const {test} = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const url = "http://127.0.0.1:8765/";
const worker = fs.readFileSync("chrome_extension/worker.js", "utf8");

function fixture(onSleep = async () => {}) {
  const calls = [], reports = [], tabs = new Map(), responses = [], executed = [];
  let listener, pair;
  const storage = () => {
    const data = {};
    return {get: async key => ({[key]:data[key]}), set:async value => Object.assign(data,value),remove:async key=>delete data[key]};
  };
  const chrome = {
    identity:{getProfileUserInfo:async options => {
      assert.equal(options.accountStatus,"ANY");
      return {email:"owner@example.com"};
    }},
    storage:{local:storage(), session:storage()},
    runtime:{id:"self",getManifest:()=>({version:"0.4.4"}),onMessage:{addListener:fn => listener=fn}},
    action:{onClicked:{addListener:fn => pair=fn}},
    tabs:{
      sendMessage:async () => {}, onRemoved:{addListener:()=>{}},
      get:async id => tabs.get(id),
      create:async args => {
        calls.push(args);
        const tab = {...args, id:calls.length, status:"complete"};
        tabs.set(tab.id,tab);
        return tab;
      },
      update:async id => assert.ok(tabs.has(id))
    },
    scripting:{executeScript:async ({target,func}) => {
      assert.equal(target.tabId,1);
      return [{result:func()}];
    }}
  };
  const page = {body:{innerText:""},labels:["Google Account: Test (owner@example.com)","Create notebook"],
    querySelectorAll:() => page.labels.map(label => ({
      checkVisibility:()=>true, getClientRects:()=>[1], closest:()=>null, getAttribute:()=>label
    }))};
  const context = vm.createContext({chrome,AbortSignal,notebookStep:()=>{},executionProtocol:"notebook-v3",sleep:onSleep,
    executeNotebook:async command=>{executed.push(command.id);return {value:"ok"};},taskTabs:new Map(),importScripts:()=>{},document:page,location:new URL("https://notebook.google.com/"),
    URL,crypto:require("node:crypto").webcrypto,fetch:async (path,args) => {
      assert.equal(path,url+"api/companion/report");
      assert.equal(args.credentials,"omit");
      reports.push({body:JSON.parse(args.body),auth:args.headers.Authorization});
      const response = responses.shift();
      if (response?.status) return {ok:false,status:response.status};
      return {ok:true,json:async()=>({token:"test-token",...response})};
    }});
  vm.runInContext(worker,context);
  const tab = {id:55,windowId:37,url};
  function send(action, extra={}, session="a".repeat(64)) {
    return new Promise(resolve => {
      if (!listener({action,session}, {tab,url,id:"self",frameId:0,...extra}, resolve)) resolve(null);
    });
  }
  const restart = () => vm.runInContext(worker,vm.createContext({...context}));
  return {send, restart, pair:()=>pair(tab),calls,reports,page,tabs,responses,executed};
}

test("worker restart preserves pairing and dashboard refresh rotates token", async () => {
  const {send,restart,pair,calls,reports} = fixture();
  await pair();
  await send("verify");
  restart();
  assert.equal((await send("check")).state,"connected");
  assert.equal(reports.at(-1).auth,"Bearer test-token");
  const fresh = "b".repeat(64);
  assert.equal((await send("authorize",{},fresh)).state,"unpaired");
  await send("check",{},fresh);
  assert.equal(reports.at(-1).auth,undefined);
  assert.equal(reports.at(-1).body.state,"homepage");
  assert.equal(calls.length,1);
});

test("lost token and rejected heartbeat require a fresh challenge", async () => {
  const {send,pair,responses,executed} = fixture();
  await pair();
  await send("check");
  responses.push({status:403},{token:"unexpected"});
  assert.equal((await send("check")).state,"expired");
  assert.equal((await send("check")).state,"expired");
  assert.deepEqual(executed,[]);
});

test("explicit profile pairing, only trusted dashboard messages, same-window reuse", async () => {
  const {send,pair,calls,reports,page,tabs} = fixture();
  assert.equal((await send("open")).state,"unpaired");
  await pair();
  for (const extra of [{url:"https://example.com/"},{id:"other"},{frameId:1}])
    assert.equal(await send("open",extra), null);
  assert.equal(await send("generate"),null);
  await send("check");
  assert.equal(calls.length,0);
  assert.equal(reports[0].body.extension_version,"0.4.4");
  assert.equal(reports[0].body.adapter,"notebook-v3");
  assert.equal(reports[0].body.email,"owner@example.com");
  await send("verify");
  assert.equal(calls[0].windowId,37);
  assert.equal(calls[0].url,"https://notebook.google.com/");
  await send("open");
  assert.equal(calls.length,1);
  assert.equal(reports.at(-1).auth,"Bearer test-token");
  assert.equal(reports.at(-1).body.state,"homepage");
  assert.equal(reports.at(-1).body.notebook,"owner@example.com");
  page.labels = ["Sign in"];
  await send("check");
  assert.equal(reports.at(-1).body.state,"sign_in");
  page.labels = ["Create notebook","Google Account: A (a@example.com)","Google Account: B (b@example.com)"];
  await send("check");
  assert.equal(reports.at(-1).body.state,"unknown");
  page.body.innerText = "You have reached the maximum number of notebooks";
  await send("check");
  assert.equal(reports.at(-1).body.state,"capacity");
  tabs.clear();
  await send("check");
  assert.equal(reports.at(-1).body.state,"closed");
  assert.equal(calls.length,1);
});

test("execution accepts only assigned tabs, approved email and exact download referrer", async () => {
  const tabs = new Map([[12,{id:12,windowId:44,url}]]);
  const writes = [], calls = [];
  let determine;
  const chrome = {
    identity:{getProfileUserInfo:async()=>({email:"owner@example.com"})},
    tabs:{
      get:async id=>tabs.get(id), onRemoved:{addListener:()=>{}},
      create:async options=>{
        const tab = {...options,id:71,status:"complete"};
        tabs.set(tab.id,tab);
        return tab;
      }
    },
    downloads:{
      onDeterminingFilename:{addListener:cb=>determine=cb},
      search:async query=>{
        assert.equal(query.id,103);
        return [{state:"complete",exists:true,filename:"C:/Downloads/"+writes[0].filename}];
      }
    },
    scripting:{executeScript:async ({target,args})=>{
      assert.equal(target.tabId,71);
      const command = args[0];
      calls.push(command.operation);
      if (command.operation==="download") {
        const item = {id:103,filename:"Test.mp4",mime:"video/mp4"};
        determine({...item,referrer:"https://notebook.google.com/notebook/bbb"},suggestion=>writes.push(suggestion));
        assert.equal(writes.length,0);
        determine({...item,referrer:command.args.url},suggestion=>writes.push(suggestion));
      }
      return [{result:{value:"ok"}}];
    }}
  };
  const context = vm.createContext({chrome,URL,setTimeout,home:"https://notebook.google.com/",
    validDashboard:tab=>tab.url===url,notebookStep:()=>{}});
  vm.runInContext(fs.readFileSync("chrome_extension/execution.js","utf8"),context);
  const invoke = (operation,override={}) => context.executeNotebook({
    operation,email:"owner@example.com",page:"a".repeat(32),deadline:Date.now()+5000,
    args:{url:"https://notebook.google.com/notebook/aaa",name:"b".repeat(48)+".mp4"},...override
  },tabs.get(12),"session");
  assert.equal((await invoke("open",{email:"wrong@example.com"})).error,"mismatch");
  assert.equal((await invoke("open",{args:{url:"https://example.com/notebook/aaa"}})).error,"closed");
  assert.equal((await invoke("eval")).error,"control");
  assert.equal((await invoke("open")).value,"ok");
  assert.equal(tabs.get(71).windowId,44);
  assert.equal((await invoke("download")).value,"b".repeat(48)+".mp4");
  assert.equal(writes.length,1);
  assert.equal(writes[0].conflictAction,"uniquify");
  tabs.get(71).windowId=9;
  assert.equal((await invoke("generate")).error,"closed");
  assert.deepEqual(calls,["open","download"]);
});

test("a concurrent Start click can finish storing its grant before dispatch", async () => {
  let waits = 0;
  const {send,pair,responses,executed} = fixture(async ms => {
    if (ms === 100 && ++waits === 2) await send("authorize");
  });
  await pair();
  await send("verify");
  responses.push({active:true,batch:42,command:{id:"first",email:"owner@example.com"}},{active:false});
  await send("check");
  assert.equal(waits,2);
  assert.deepEqual(executed,["first"]);
});

test("one workspace Start click authorizes just its assigned batch", async () => {
  const {send,pair,responses,executed,reports} = fixture();
  await pair();
  await send("check");
  await send("verify");
  const task = batch => ({active:true,batch,command:{id:String(batch),email:"owner@example.com"}});
  responses.push(task(11),{active:false});
  await send("check");
  assert.equal(reports.at(-1).body.reply.error,"approval");
  assert.deepEqual(executed,[]);
  await send("authorize");
  responses.push(task(12),{active:true},{active:false});
  await send("check");
  assert.deepEqual(executed,["12"]);
  assert.ok(reports.some(r=>r.body.reply?.id === "12" && r.body.reply.value === "ok"));
  responses.push(task(13),{active:false});
  await send("check");
  assert.equal(reports.at(-1).body.reply.error,"approval");
  assert.deepEqual(executed,["12"]);
});


test("toolbar restores a missing content script after reload on the exact dashboard only", async () => {
  const injected = [];
  let click;
  const chrome = {
    action:{onClicked:{addListener:fn=>click=fn}},
    runtime:{onMessage:{addListener:()=>{}}},
    storage:{local:{get:async()=>({instance:"a".repeat(32)})}},
    tabs:{onRemoved:{addListener:()=>{}},get:async id=>({id,url}),
          sendMessage:async()=>{throw Error("Receiving end does not exist");}},
    scripting:{executeScript:async options=>injected.push(options)}
  };
  vm.runInNewContext(worker,{chrome,importScripts:()=>{}});
  await click({id:5,url:url+"other"});
  await click({id:5,url,incognito:true});
  await click({id:5,url});
  assert.equal(injected.length,1);
  assert.equal(injected[0].target.tabId,5);
  assert.equal(injected[0].files[0],"dashboard.js");
});

test("packaged worker loads the real adapter and reports its manifest version", async () => {
  const manifest = JSON.parse(fs.readFileSync("chrome_extension/manifest.json","utf8"));
  let observed;
  const event = {addListener:()=>{}};
  const chrome = {
    runtime:{getManifest:()=>manifest,onMessage:event},
    action:{onClicked:event},tabs:{onRemoved:event},
    downloads:{onDeterminingFilename:event},
    identity:{getProfileUserInfo:async()=>({})},
    storage:{local:{get:async()=>({instance:"a".repeat(32)})},session:{get:async()=>({}),set:async()=>{}}}
  };
  const context = vm.createContext({chrome,AbortSignal,fetch:async (_,args)=>{
    observed=JSON.parse(args.body);
    return {ok:true,json:async()=>({token:"mock"})};
  }});
  context.importScripts=(...files)=>files.forEach(file=>
    vm.runInContext(fs.readFileSync("chrome_extension/"+file,"utf8"),context));
  vm.runInContext(worker,context);
  await context.report({session:"b".repeat(64),action:"check"},{id:5});
  assert.equal(observed.adapter,"notebook-v3");
  assert.equal(observed.extension_version,"0.4.4");
});


test("re-injected bridge ignores a late response from the previous challenge", async () => {
  const reports = [], pending = [];
  let changed, click;
  const panel = {dataset:{session:"a".repeat(64)},addEventListener:(name,fn)=>click=fn};
  const root = {};
  const context = vm.createContext({location:{href:url},top:root,window:root,
    navigator:{userActivation:{isActive:true}},
    document:{getElementById:()=>panel,addEventListener:()=>{}},
    MutationObserver:class {constructor(fn){changed=fn;} observe(){}},
    setInterval:()=>{},
    chrome:{runtime:{id:"self",getManifest:()=>({version:"0.4.4"}),onMessage:{addListener:()=>{}},
      sendMessage:message=>{reports.push(message);return new Promise(resolve=>pending.push(resolve));}}}});
  const bridge = fs.readFileSync("chrome_extension/dashboard.js","utf8");
  vm.runInContext(bridge,context);
  vm.runInContext(bridge,context);
  assert.equal(reports.length,1);
  panel.dataset.session="b".repeat(64);
  changed();
  pending.shift()({state:"expired"});
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(panel.dataset.bridge,"installed");
  assert.equal(reports[1].session,panel.dataset.session);
  pending.shift()({state:"connected"});
  await new Promise(resolve=>setImmediate(resolve));
  click({target:{id:"workspace-verify"},isTrusted:true});
  assert.equal(panel.dataset.bridge,"checking");
  assert.equal(reports.at(-1).action,"verify");
  pending.shift()({state:"connected"});
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(panel.dataset.bridge,"connected");
});
