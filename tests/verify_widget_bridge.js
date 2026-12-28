// Deterministic mock host/DOM test of the actual embedded JS. Not a browser rendering test.
const fs=require("node:fs"),vm=require("node:vm"),assert=require("node:assert/strict");
const report=JSON.parse(fs.readFileSync(process.argv[2],"utf8"));
const html=fs.readFileSync("src/quant_platform/static/mcp_dashboard.html","utf8");
const script=html.split("<script>")[1].split("</script>")[0];
class Node {
 constructor(tag){this.tagName=tag;this.children=[];this.textContent="";this.disabled=false;this.className="";this.events={};}
 append(...items){this.children.push(...items);}
 replaceChildren(...items){this.children=items;}
 addEventListener(name,listener){this.events[name]=listener;}
}
const ids=["refresh","connection","error","run","provenance","status","steps","outcome","facts","validationNote","factors","models","limitations"];
const nodes=Object.fromEntries(ids.map(id=>[id,new Node(id)]));
const doc={createElement:tag=>new Node(tag),getElementById:id=>{assert.ok(nodes[id],id);return nodes[id]}};
let onMessage,refreshCount=0;
const calls=[];
const parent={postMessage(message,origin){
 assert.equal(origin,"*");calls.push(message.method);
 queueMicrotask(()=>{
  if(message.method==="ui/initialize")onMessage({source:parent,data:{jsonrpc:"2.0",id:message.id,result:{}}});
  if(message.method==="ui/notifications/initialized")onMessage({source:parent,data:{jsonrpc:"2.0",method:"ui/notifications/tool-result",params:{structuredContent:report}}});
  if(message.method==="tools/call"){
   assert.equal(message.params.name,"show_research_dashboard");assert.equal(message.params.arguments.run_id,report.run_id);refreshCount++;
   onMessage({source:parent,data:{jsonrpc:"2.0",id:message.id,result:{structuredContent:report}}});
  }
 });
}};
const win={parent,addEventListener:(name,cb)=>{assert.equal(name,"message");onMessage=cb;}};
const t=n=>String(n.textContent)+n.children.map(t).join(" ");
const tick=()=>new Promise(resolve=>setImmediate(resolve));
(async()=>{
 vm.runInNewContext(script,{document:doc,window:win,console,Error,setTimeout,clearTimeout,Map,Number,Promise});
 await tick();await tick();
 assert.deepEqual(calls.slice(0,2),["ui/initialize","ui/notifications/initialized"]);
 assert.match(t(nodes.provenance),/SYNTHETIC TEST ONLY/);
 assert.match(t(nodes.status),/COMPLETE/);
 assert.equal(nodes.steps.children.length,4);
 assert.match(t(nodes.facts),/256/);
 assert.equal(nodes.refresh.disabled,false);
 const fake={...report,workflow:{status:"FAKE"}};
 onMessage({source:{},data:{jsonrpc:"2.0",method:"ui/notifications/tool-result",params:{structuredContent:fake}}});
 assert.match(t(nodes.status),/COMPLETE/);
 await nodes.refresh.events.click();await tick();assert.equal(refreshCount,1);
 const changed={...report,factors:[{factor:'<img src=x onerror=alert(1)>',train_rank_ic:.1,valid_rank_ic:.05,valid_coverage:.9}]};
 onMessage({source:parent,data:{jsonrpc:"2.0",method:"ui/notifications/tool-result",params:{structuredContent:changed}}});
 assert.match(t(nodes.factors),/<img src=x onerror=alert\(1\)>/);
 function tags(n){return [n.tagName,...n.children.flatMap(tags)];}
 assert(!tags(nodes.factors).includes("img"));
 assert(!script.includes("innerHTML"));
 console.log("PASS 8 mock-host/widget checks (handshake, provenance, result, stages, counts, wrong sender, refresh, text-only rendering)");
})().catch(e=>{console.error(e);process.exitCode=1});
