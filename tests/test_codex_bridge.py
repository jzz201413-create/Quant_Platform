import asyncio
import json
import re
import shutil
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from quant_platform.codex_bridge import AppServerRPC, CodexBridge, CodexError, configuration, READ_TOOLS, WRITE_TOOLS
from quant_platform.config import Modules
from quant_platform.dashboard import create_app
from quant_platform.mcp_server import build_server
from quant_platform.service import ResearchService

MOCK = r'''
import json,sys
mode=sys.argv[1]
def out(x):
    print(json.dumps(x),flush=True)
def event(m,p):
    out({"method":m,"params":p})
for line in sys.stdin:
    msg=json.loads(line)
    m=msg.get("method")
    if not m:
        if msg.get("id")=="approval":
            assert "error" in msg and "result" not in msg
            event("item/agentMessage/delta",{"threadId":"t","turnId":"u","itemId":"i","delta":"denied"})
            event("turn/completed",{"threadId":"t","turn":{"id":"u","status":"completed"}})
        continue
    if m=="initialized":continue
    p=msg["params"]
    if m=="initialize":r={"userAgent":"mock"}
    elif m=="account/read":
        assert p=={"refreshToken":False}
        r={"account":{"type":"apiKey" if mode=="api" else "chatgpt","email":"DO_NOT_EXPOSE"}}
    elif m=="thread/start":
        assert p["sandbox"]=="read-only" and p["approvalPolicy"]=="never" and p["ephemeral"]
        r={"thread":{"id":"t"},"sandbox":{"type":"dangerFullAccess" if mode=="unsafe" else "readOnly"},"approvalPolicy":"never","modelProvider":"openai","cwd":p["cwd"]}
    elif m=="turn/start":
        r={"turn":{"id":"u","status":"inProgress"}}
    elif m=="turn/interrupt":r={}
    else:raise AssertionError(m)
    out({"id":msg["id"],"result":r})
    if m=="turn/start":
        event("turn/started",{"threadId":"t","turn":{"id":"u"}})
        if mode=="approval":
            out({"method":"item/commandExecution/requestApproval","id":"approval","params":{"secret":"DO_NOT_EXPOSE"}})
        elif mode!="interrupt":
            event("item/agentMessage/delta",{"threadId":"t","turnId":"u","itemId":"i","delta":"First "})
            event("item/agentMessage/delta",{"threadId":"t","turnId":"u","itemId":"i","delta":"second"})
            event("item/completed",{"threadId":"t","turnId":"u","item":{"id":"i","type":"agentMessage","text":"First second"}})
            event("turn/completed",{"threadId":"t","turn":{"id":"u","status":"completed"}})
    if m=="turn/interrupt":
        assert p=={"threadId":"t","turnId":"u"}
        event("turn/completed",{"threadId":"t","turn":{"id":"u","status":"interrupted"}})
'''

def bridge(tmp_path,mode):
    f=tmp_path/"mock.py"
    f.write_text(MOCK)
    return CodexBridge(tmp_path,tmp_path/"modules",command=[sys.executable,str(f),mode])

def wait(b):
    for _ in range(200):
        s=b.state()
        if not s["busy"]:return s
        time.sleep(.01)
    raise AssertionError("Turn did not complete")

@pytest.mark.parametrize("mode",["normal","approval","interrupt"])
def test_mock_protocol(tmp_path,mode):
    b=bridge(tmp_path,mode)
    try:
        assert b.connect()["connected"]
        assert "DO_NOT_EXPOSE" not in json.dumps(b.state())
        b.send("test research")
        if mode=="interrupt":
            assert b.state()["can_interrupt"]
            with pytest.raises(CodexError):b.new_thread()
            b.interrupt()
        s=wait(b)
        if mode=="normal":assert s["messages"][-1]["text"]=="First second"
        if mode=="approval":assert s["messages"][-1]["text"]=="denied"
        if mode=="interrupt":assert s["status"]=="Interrupted"
        assert "DO_NOT_EXPOSE" not in json.dumps(s)
        assert not b.new_thread()["messages"]
    finally:b.close()

@pytest.mark.parametrize("mode",["api","unsafe"])
def test_reject_wrong_account_or_policy(tmp_path,mode):
    b=bridge(tmp_path,mode)
    try:
        with pytest.raises(CodexError):
            b.connect()
            b.send("cannot infer")
        assert not b.state()["connected"]
    finally:b.close()

def test_mcp_scope(tmp_path):
    s=ResearchService(tmp_path,Modules(tmp_path/"modules"))
    async def check():
        read={t.name:t for t in await build_server(s,plugin_dev=True,read_data=True).list_tools()}
        write={t.name:t for t in await build_server(s,True,allow_ingest=True,plugin_dev=True,read_data=True,no_seal=True).list_tools()}
        assert all(read[k].annotations.readOnlyHint for k in READ_TOOLS)
        assert not set(WRITE_TOOLS)&set(read)
        assert set(WRITE_TOOLS)<=set(write) and "seal_dataset" not in write
    asyncio.run(check())
    s.executor.shutdown()

def test_dashboard_local_api(tmp_path):
    service=ResearchService(tmp_path,Modules(tmp_path/"modules"))
    b=bridge(tmp_path,"normal")
    with TestClient(create_app(service,codex=b)) as c:
        home=c.get("/")
        assert all('id="'+x+'"' in home.text for x in ("data","factorpanel","strategypanel","codexpanel"))
        token=re.search(r'const token="([^"]+)"',home.text).group(1)
        headers={"X-Quant-Session":token}
        assert c.post("/api/codex/connect").status_code==403
        assert c.post("/api/codex/connect",headers={**headers,"origin":"https://evil.test"}).status_code==403
        assert c.post("/api/codex/connect",headers=headers).json()["connected"]
        assert c.post("/api/codex/send",headers=headers,json={"prompt":"test","cwd":"/"}).status_code==422
        assert c.post("/api/codex/send",headers=headers,json={"prompt":"test"}).status_code==200
        assert wait(b)["messages"][-1]["text"]=="First second"
        assert c.get("/api/codex/state",headers=headers).status_code==200
        assert c.post("/api/data/seal",headers=headers,json={"dataset_id":"none","confirmed":False}).status_code==403
        assert c.get("/api/data").json()=={"datasets":[]}
    service.executor.shutdown()

@pytest.mark.skipif(shutil.which("codex") is None,reason="Optional official local CLI")
def test_real_initialize_only(tmp_path,monkeypatch):
    home=tmp_path/"codex-home";home.mkdir()
    monkeypatch.setenv("CODEX_HOME",str(home))
    argv=[shutil.which("codex"),"app-server","--listen","stdio://",*configuration(tmp_path,tmp_path/"modules")]
    rpc=AppServerRPC(argv,tmp_path)
    try:assert isinstance(rpc.initialize(),dict)
    finally:rpc.close()

def test_isolated_home(tmp_path, monkeypatch):
    from quant_platform.codex_bridge import isolated_home
    monkeypatch.setattr(Path,"home",lambda:tmp_path)
    home=isolated_home()
    assert home==tmp_path/".quant-platform"/"codex-home"
    assert home.stat().st_mode&0o077==0
    (home/"config.toml").write_text('[mcp_servers.other]\ncommand="dummy"\n')
    with pytest.raises(CodexError):isolated_home()

@pytest.mark.parametrize("write",[False,True])
def test_real_mcp_stdio_scope(tmp_path,write):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    async def check():
        args=["-m","quant_platform.cli","--workspace",str(tmp_path),"--modules",str(tmp_path/"modules"),"mcp","--plugin-dev","--read-data"]
        if write:args += ["--allow-ingest","--allow-start","--no-seal"]
        p=StdioServerParameters(command=sys.executable,args=args,env={"PYTHONPATH":str(Path(__file__).resolve().parents[1]/"src")})
        async with stdio_client(p) as (r,w):
            async with ClientSession(r,w) as session:
                await session.initialize()
                names={t.name for t in (await session.list_tools()).tools}
                assert set(READ_TOOLS)<=names and "seal_dataset" not in names
                assert (set(WRITE_TOOLS)<=names)==write
                result=await session.call_tool("list_datasets",{})
                assert not result.isError
    asyncio.run(check())
