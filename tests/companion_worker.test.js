"use strict";
// Run with node --test tests/companion_worker.test.js. No Chrome or Google access.
const {test} = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const url = "http://127.0.0.1:8765/";
const worker = fs.readFileSync("chrome_extension/worker.js", "utf8");

function fixture() {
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
    runtime:{id:"self",onMessage:{addListener:fn => listener=fn}},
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
  const context = vm.createContext({chrome,AbortSignal,sleep:async()=>{},
    executeNotebook:async command=>{executed.push(command.id);return {value:"ok"};},taskTabs:new Map(),importScripts:()=>{},document:page,location:new URL("https://notebook.google.com/"),
    URL,crypto:require("node:crypto").webcrypto,fetch:async (path,args) => {
      assert.equal(path,url+"api/companion/report");
      assert.equal(args.credentials,"omit");
      reports.push({body:JSON.parse(args.body),auth:args.headers.Authorization});
      return {ok:true,json:async()=>({token:"test-token",...responses.shift()})};
    }});
  vm.runInContext(worker,context);
  const tab = {id:55,windowId:37,url};
  function send(action, extra={}) {
    return new Promise(resolve => {
      if (!listener({action,session:"a".repeat(64)}, {tab,url,id:"self",frameId:0,...extra}, resolve)) resolve(null);
    });
  }
  return {send, pair:()=>pair(tab),calls,reports,page,tabs,responses,executed};
}

test("explicit profile pairing, only trusted dashboard messages, same-window reuse", async () => {
  const {send,pair,calls,reports,page,tabs} = fixture();
  assert.equal((await send("open")).state,"unpaired");
  await pair();
  for (const extra of [{url:"https://example.com/"},{id:"other"},{frameId:1}])
    assert.equal(await send("open",extra), null);
  assert.equal(await send("generate"),null);
  await send("check");
  assert.equal(calls.length,0);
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
