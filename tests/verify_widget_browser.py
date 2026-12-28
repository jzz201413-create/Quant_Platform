"""Launch an isolated test browser and a mock MCP Apps host; not a live ChatGPT client."""
import json,sys,os
from pathlib import Path
from playwright.sync_api import sync_playwright,expect

def main():
    report=json.loads(Path(sys.argv[1]).read_text())
    widget=Path("src/quant_platform/static/mcp_dashboard.html").read_text()
    with sync_playwright() as p:
        browser=p.chromium.launch(executable_path=os.environ.get("CHROMIUM","/usr/bin/chromium"),headless=True)
        page=browser.new_page(viewport={"width":760,"height":1050},device_scale_factor=1)
        errors=[];page.on("pageerror",lambda e:errors.append(str(e)))
        page.set_content('<html><body style="margin:0"><iframe id="widget" title="MCP host simulation" sandbox="allow-scripts" style="border:0;width:100%;height:1035px"></iframe></body></html>')
        page.evaluate("""({widget,report})=>{
          const frame=document.getElementById('widget');
          window.calls=[];
          window.addEventListener('message',event=>{
            if(event.source!==frame.contentWindow)return;
            const m=event.data;
            if(!m||m.jsonrpc!=='2.0')return;
            window.calls.push(m.method);
            if(m.method==='ui/initialize'){
              frame.contentWindow.postMessage({jsonrpc:'2.0',id:m.id,result:{protocolVersion:'2026-01-26',hostInfo:{name:'local-test-host',version:'1'},hostCapabilities:{}}},'*');
            } else if(m.method==='ui/notifications/initialized'){
              frame.contentWindow.postMessage({jsonrpc:'2.0',method:'ui/notifications/tool-result',params:{structuredContent:report}},'*');
            } else if(m.method==='tools/call'){
              if(m.params.name!=='show_research_dashboard'||m.params.arguments.run_id!==report.run_id)throw Error('Unexpected widget call');
              frame.contentWindow.postMessage({jsonrpc:'2.0',id:m.id,result:{structuredContent:report}},'*');
            }
          });
          window.injectQuote=()=>{
           const changed=JSON.parse(JSON.stringify(report));changed.factors=[{factor:'<img src=x onerror=alert(1)>',train_rank_ic:0.1,valid_rank_ic:0.05,valid_coverage:0.9}];
           frame.contentWindow.postMessage({jsonrpc:'2.0',method:'ui/notifications/tool-result',params:{structuredContent:changed}},'*');
          };
          frame.srcdoc=widget;
        }""",{"widget":widget,"report":report})
        f=page.frame_locator("#widget")
        expect(f.locator("#provenance")).to_contain_text("SYNTHETIC TEST ONLY")
        expect(f.locator("#status")).to_have_text("Workflow: COMPLETE")
        expect(f.locator("#outcome")).to_contain_text(report["workflow"]["outcome"])
        expect(f.locator("#facts")).to_contain_text("256")
        expect(f.locator("#steps li")).to_have_count(4)
        expect(f.locator("#refresh")).to_be_enabled()
        f.locator("#refresh").click()
        page.wait_for_function("window.calls.includes('tools/call')")
        expect(f.locator("#refresh")).to_be_enabled()
        if len(sys.argv)>2:page.locator("#widget").screenshot(path=sys.argv[2])
        page.evaluate("window.injectQuote()")
        expect(f.locator("#factors")).to_contain_text("<img src=x onerror=alert(1)>")
        assert f.locator("#factors img").count()==0
        assert not errors,errors
        print("PASS sandboxed iframe, MCP bridge handshake, dynamic result, refresh, synthetic banner and text-only rendering")
        browser.close()
if __name__=="__main__":main()
