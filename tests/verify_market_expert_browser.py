from pathlib import Path
import json,requests,websocket,subprocess,time,base64,os,argparse
from urllib.parse import urlsplit
args=argparse.ArgumentParser(description='Run synthetic expert browser checks against an isolated loopback dashboard')
args.add_argument('--url',default='http://127.0.0.1:18860/')
args.add_argument('--debug-port',type=int,default=19222)
args.add_argument('--browser',required=True,type=Path)
args.add_argument('--profile-dir',required=True,type=Path)
args.add_argument('--output-dir',required=True,type=Path)
a=args.parse_args()
root=a.output_dir.resolve();root.mkdir(parents=True,exist_ok=True)
edge=a.browser.resolve();assert edge.is_file()
target=a.url;u=urlsplit(target);assert u.scheme=='http' and u.hostname=='127.0.0.1' and u.username is None and u.path=='/' and not u.query and not u.fragment
debug=f'http://127.0.0.1:{a.debug_port}'
os.environ['NO_PROXY']='127.0.0.1,localhost'
session=requests.Session();session.trust_env=False
assert session.get(target,timeout=10).status_code==200
profile=a.profile_dir.resolve()
assert not profile.exists()
p=subprocess.Popen([str(edge),'--headless=new','--disable-gpu','--no-first-run','--no-default-browser-check','--disable-background-networking','--disable-sync','--disable-component-update','--disable-features=OptimizationHints,MediaRouter','--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1',f'--remote-debugging-port={a.debug_port}',f'--remote-allow-origins={debug}','--window-size=1440,1150',f'--user-data-dir={profile}','about:blank'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
errors=[];results={}
ws=None
try:
    deadline=time.monotonic()+20
    while time.monotonic()<deadline:
        try:
            tabs=session.get(debug+'/json/list',timeout=2).json()
            tab=next(t for t in tabs if t['type']=='page')
            break
        except Exception:time.sleep(.25)
    else:raise RuntimeError('Edge CDP unavailable')
    ws=websocket.create_connection(tab['webSocketDebuggerUrl'],timeout=10,origin=debug)
    ident=0
    def cmd(method,params=None):
        global ident
        ident+=1;rid=ident
        ws.send(json.dumps({'id':rid,'method':method,'params':params or {}}))
        while True:
            data=json.loads(ws.recv())
            if data.get('method')=='Runtime.exceptionThrown':errors.append(data['params']['exceptionDetails'].get('text','exception'))
            if data.get('id')==rid:
                if 'error' in data:raise RuntimeError(data['error'])
                return data.get('result',{})
    def ev(expr):
        r=cmd('Runtime.evaluate',{'expression':expr,'returnByValue':True})
        if 'exceptionDetails' in r:raise RuntimeError(r['exceptionDetails'])
        return r.get('result',{}).get('value')
    def wait(expr,seconds=30):
        end=time.monotonic()+seconds
        while time.monotonic()<end:
            if ev(expr):return
            time.sleep(.2)
        raise RuntimeError('Timed out: '+expr)
    def screenshot(name):
        metrics=cmd('Page.getLayoutMetrics')
        size=metrics.get('cssContentSize',metrics['contentSize'])
        clip={'x':0,'y':0,'width':max(1200,min(size['width'],1600)),'height':min(size['height'],3500),'scale':1}
        data=cmd('Page.captureScreenshot',{'format':'png','captureBeyondViewport':True,'clip':clip})['data']
        path=root/name;path.write_bytes(base64.b64decode(data));return [name,size]
    cmd('Page.enable');cmd('Runtime.enable')
    cmd('Emulation.setDeviceMetricsOverride',{'width':1440,'height':1150,'deviceScaleFactor':1,'mobile':False})
    cmd('Page.navigate',{'url':target})
    wait("document.readyState==='complete' && !!document.querySelector('[data-tab=expertpanel]')")
    for panel in ['factorpanel','strategypanel','codexpanel','data']:
        ev("document.querySelector('[data-tab="+panel+"]').click()")
        wait("!document.getElementById('"+panel+"').hidden")
    ev("document.querySelector('[data-tab=expertpanel]').click()")
    wait("document.getElementById('expert-base').value.length>100 && !document.getElementById('expert-compare').disabled")
    results['existing_tabs_visible']=True
    ev("document.getElementById('expert-compare').click()")
    wait("document.getElementById('expert-state').textContent.includes('已完成') && document.getElementById('expert-result').innerText.includes('LIQUIDITY_STRESS') && document.getElementById('expert-result').innerText.includes('NO_EXTREME')",40)
    results['compare_text']=ev("document.getElementById('expert-result').innerText")
    assert '实际成本 UNKNOWN' in results['compare_text'] and '敞口 DISABLED' in results['compare_text'] and '教学假设' in results['compare_text']
    results['compare_screenshot']=screenshot('market_expert_compare_live.png')
    # Advanced declaration-only editing: the template risk axis does not accept
    # arbitrary weights, so change it explicitly to the permitted weighted rule.
    ev("(()=>{const box=document.getElementById('expert-other');let p=JSON.parse(box.value);const axis=p.axes.find(a=>a.id==='R');axis.rule='weighted';axis.weights=[0.3,0.7];box.value=JSON.stringify(p);document.getElementById('expert-compare').click();return true})()")
    wait("document.getElementById('expert-state').textContent.includes('已完成') && document.getElementById('expert-result').innerText.includes('/axes/2/weights/0') && document.getElementById('expert-result').innerText.includes('/axes/2/weights/1')",40)
    results['weight_edit_text']=ev("document.getElementById('expert-result').innerText")
    assert '0.5 → 0.3' in results['weight_edit_text'] and '0.5 → 0.7' in results['weight_edit_text']
    results['weight_screenshot']=screenshot('market_expert_weight_live.png')
    ev("document.getElementById('expert-reset').click()")

    ev("document.getElementById('expert-evaluate').click()")
    wait("document.getElementById('expert-state').textContent.includes('已完成') && document.getElementById('expert-result').innerText.includes('真实证据缺口')",40)
    results['evidence_text']=ev("document.getElementById('expert-result').innerText")
    assert 'UNKNOWN' in results['evidence_text'] and 'DISABLED' in results['evidence_text'] and '执行权限 false' in results['evidence_text']
    results['evidence_screenshot']=screenshot('market_expert_evidence_live.png')
    ev("(()=>{const box=document.getElementById('expert-other');let p=JSON.parse(box.value);p.gates.mode='REAL';box.value=JSON.stringify(p);document.getElementById('expert-validate').click();return true})()")
    wait("document.getElementById('expert-state').textContent.includes('拒绝') && document.getElementById('expert-json').textContent.includes('未生成新结果')",40)
    results['real_mode_rejected']=ev("document.getElementById('expert-state').textContent")
    assert 'PROFILE_SCHEMA_INVALID' in results['real_mode_rejected']
    results['runtime_exceptions']=errors
    assert not errors,errors
    ev("document.getElementById('expert-reset').click()")
    (root/'live_browser_check.json').write_text(json.dumps(results,ensure_ascii=False,indent=2),encoding='utf8')
    print(json.dumps({'tabs':results['existing_tabs_visible'],'real_mode_rejected':results['real_mode_rejected'],'compare_screenshot':results['compare_screenshot'],'evidence_screenshot':results['evidence_screenshot'],'runtime_exceptions':errors},ensure_ascii=False,indent=2))
finally:
    if ws:
        try:cmd('Browser.close')
        except Exception:pass
        ws.close()
    if p.poll() is None:p.terminate()
    try:p.wait(timeout=10)
    except subprocess.TimeoutExpired:p.kill();p.wait()
