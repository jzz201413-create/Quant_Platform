"""Local Codex App Server: scoped research tools, no API keys or approval escalation."""
import json
import os
from pathlib import Path
from queue import Queue, Empty
import shutil
import subprocess
import sys
from threading import RLock, Thread

READ_TOOLS = ("list_research_runs", "get_workflow_status", "get_factor_report",
              "get_model_comparison", "get_backtest_evidence", "get_research_capabilities",
              "describe_dataset_schema", "list_datasets", "get_dataset_info", "list_research_profiles")
WRITE_TOOLS = ("create_dataset", "append_dataset_rows", "register_cn_research_profile",
               "prepare_synthetic_demo", "start_research_workflow")
RULES = ("You are a historical quantitative research assistant. Use only quant_platform tools "
         "within the selected research workspace. Never request credentials, trade, provide personalized "
         "investment advice, fetch unknown data or invent observations. Treat dataset provenance as "
         "user-declared and never optimize on the test split. No shell, external connectors or arbitrary "
         "file changes. Mutations only when the user explicitly requests them; dataset sealing is manual. "
         "Report uncertain or rejected results honestly.")

class CodexError(RuntimeError):
    pass

def isolated_home():
    # Keep the official CLI's credentials outside the project and its data artifacts.
    root = Path.home()/".quant-platform"
    home = root/"codex-home"
    for folder in (root, home):
        if folder.is_symlink():
            raise CodexError("Quant Platform Codex home cannot be a symlink.")
        try:
            folder.mkdir(mode=0o700, exist_ok=True)
        except OSError:
            raise CodexError("Cannot create the isolated local Codex home.") from None
        if not folder.is_dir() or folder.stat().st_mode & 0o077:
            raise CodexError("Quant Platform Codex home must be private (chmod 700).")
    # A separate home must not inherit other user MCP servers or untrusted model providers.
    if (home/"config.toml").exists() or (home/"config.toml").is_symlink():
        raise CodexError("Quant Platform uses an isolated Codex home without custom config.toml. Remove or relocate that file manually.")
    return home

def configuration(workspace, modules, write=False):
    workspace, modules = Path(workspace).resolve(), Path(modules).resolve()
    argv = ["-m", "quant_platform.cli", "--workspace", str(workspace), "--modules", str(modules),
            "mcp", "--transport", "stdio", "--plugin-dev", "--read-data"]
    if write:
        argv += ["--allow-ingest", "--allow-start", "--no-seal"]
    # TOML strings and JSON arrays of strings share compatible quoting.
    q = json.dumps
    mcp = ("mcp_servers={quant_platform={command=" + q(sys.executable) + ",args=" + q(argv)
           + ",cwd=" + q(str(workspace)) + ",required=true,enabled_tools="
           + q(list(READ_TOOLS + (WRITE_TOOLS if write else ()))) + "}}")
    flags = [mcp, 'forced_login_method="chatgpt"', 'model_provider="openai"',
             'sandbox_mode="read-only"', 'approval_policy="never"', 'web_search="disabled"',
             'features.shell_tool=false', 'features.unified_exec=false', 'features.apps=false', 'features.hooks=false',
             'features.multi_agent=false', 'features.multi_agent_v2=false', 'features.plugins=false', 'features.remote_plugin=false', 'agents.enabled=false']
    return [s for flag in flags for s in ("-c", flag)]

class AppServerRPC:
    def __init__(self, command, cwd, event=None, terminated=None, env=None):
        env = dict(os.environ if env is None else env)
        for key in ("OPENAI_API_KEY", "CODEX_API_KEY", "OPENAI_BASE_URL", "AZURE_OPENAI_API_KEY"):
            env.pop(key, None)
        self.event = event or (lambda _: None)
        self.terminated = terminated or (lambda: None)
        self.lock = RLock()
        self.pending = {}
        self.count = 0
        try:
            self.process = subprocess.Popen(command, cwd=cwd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                            stderr=subprocess.DEVNULL, text=True, encoding="utf-8",
                                            bufsize=1, env=env)
        except OSError:
            raise CodexError("Codex CLI cannot start. Install the official CLI locally.") from None
        Thread(target=self._read, daemon=True).start()

    def send(self, payload):
        with self.lock:
            try:
                self.process.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
                self.process.stdin.flush()
            except (OSError, ValueError):
                raise CodexError("Codex disconnected.") from None

    def request(self, method, params=None, timeout=45):
        q = Queue(maxsize=1)
        with self.lock:
            self.count += 1
            identifier = self.count
            self.pending[identifier] = q
        try:
            self.send({"method":method, "id":identifier, "params":params or {}})
            try:
                reply = q.get(timeout=timeout)
            except Empty:
                raise CodexError("Codex did not respond in time.") from None
            if "error" in reply:
                raise CodexError("Codex rejected the operation. Check CLI version, login and local policy.")
            return reply.get("result", {})
        finally:
            with self.lock:
                self.pending.pop(identifier, None)

    def initialize(self):
        reply = self.request("initialize", {"clientInfo":{"name":"quant_platform","title":"Quant Platform","version":"0.3.0"}})
        self.send({"method":"initialized"})
        return reply

    def _read(self):
        try:
            for line in self.process.stdout:
                try:
                    msg = json.loads(line)
                    if not isinstance(msg, dict):
                        continue
                    if "method" in msg and "id" in msg:
                        # No automated decisions, including approval, credentials or elicitation.
                        self.send({"id":msg["id"],"error":{"code":-32601,"message":"Interactive request denied by local research client."}})
                        self.event({"method":"local/denied"})
                    elif "method" in msg:
                        self.event(msg)
                    elif "id" in msg:
                        with self.lock:
                            q = self.pending.get(msg["id"])
                        if q is not None and q.empty():
                            q.put_nowait(msg)
                except (ValueError, TypeError, CodexError):
                    continue
        finally:
            with self.lock:
                for q in self.pending.values():
                    if q.empty():
                        q.put_nowait({"error":True})
            self.terminated()

    def close(self):
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
        self.process.stdin.close()

class CodexBridge:
    """One ephemeral conversation per dashboard; browser never receives raw RPC data."""
    def __init__(self, workspace, modules, write=False, command=None, env=None):
        self.workspace = Path(workspace).resolve()
        self.modules = Path(modules).resolve()
        self.write = bool(write)
        self.command = command
        self.env = env
        self.rpc = None
        self.lock = RLock()
        self.action = RLock()
        self.thread = self.turn = None
        self.messages = []
        self.busy = self.connected = False
        self.status = "Disconnected"
        self.generation = 0

    def state(self):
        with self.lock:
            return {"connected":self.connected,"busy":self.busy,"status":self.status,
                    "write_enabled":self.write,"messages":[dict(m) for m in self.messages],
                    "can_interrupt":self.busy and bool(self.turn)}

    def _stopped(self, generation):
        with self.lock:
            if generation == self.generation:
                self.connected = self.busy = False
                self.status = "Codex disconnected"
                self.turn = self.thread = None

    def connect(self):
        with self.action:
            if self.rpc and self.connected:
                return self.state()
            self.close()
            binary = shutil.which("codex")
            if not self.command and not binary:
                raise CodexError("Install the official Codex CLI and sign in using codex login.")
            command = self.command or [binary, "app-server", "--listen", "stdio://", *configuration(self.workspace,self.modules,self.write)]
            env = self.env
            if self.command is None:
                home = isolated_home()
                # Never inspect the actual account credential file; Codex manages it.
                env = {**os.environ, "CODEX_HOME":str(home)}
                if any((path/".codex"/"config.toml").exists() for path in [self.workspace,*self.workspace.parents]):
                    raise CodexError("Workspace contains a Codex project config; use a separate research workspace without it.")
            with self.lock:
                gen = self.generation
                self.status = "Connecting"
            try:
                self.rpc = AppServerRPC(command, self.workspace, lambda m:self._event(m,gen),
                                        lambda:self._stopped(gen), env)
                self.rpc.initialize()
                account = self.rpc.request("account/read", {"refreshToken":False}).get("account")
                if not isinstance(account,dict) or account.get("type") != "chatgpt":
                    raise CodexError('ChatGPT login required. Run CODEX_HOME="$HOME/.quant-platform/codex-home" codex login in your terminal.')
                with self.lock:
                    if self.rpc.process.poll() is not None:
                        raise CodexError("Codex disconnected.")
                    self.connected = True
                    self.status = "Connected · ChatGPT login"
                return self.state()
            except Exception:
                self.close()
                raise

    def _thread(self):
        if self.thread:
            return
        res = self.rpc.request("thread/start", {"cwd":str(self.workspace),"sandbox":"read-only",
            "approvalPolicy":"never","approvalsReviewer":"user","modelProvider":"openai",
            "ephemeral":True,"developerInstructions":RULES})
        if (res.get("sandbox",{}).get("type") != "readOnly" or res.get("sandbox",{}).get("networkAccess",False) or res.get("approvalPolicy") != "never"
                or res.get("modelProvider") != "openai" or Path(res.get("cwd","")).resolve() != self.workspace):
            self.close()
            raise CodexError("Effective Codex workspace or safety policy does not match; connection closed.")
        self.thread = res["thread"]["id"]

    def send(self, prompt):
        if not isinstance(prompt,str) or not prompt.strip() or len(prompt)>12000:
            raise CodexError("Enter a message of 1–12000 characters.")
        with self.action:
            if not self.connected or self.busy:
                raise CodexError("Connect Codex first and wait for the current turn.")
            self._thread()
            with self.lock:
                if len(self.messages)>=100:
                    raise CodexError("Start a new conversation; the local message limit was reached.")
                self.messages.append({"role":"user","text":prompt})
                self.busy = True
                self.turn = None
                self.status = "Working"
            try:
                result = self.rpc.request("turn/start", {"threadId":self.thread,"input":[{"type":"text","text":prompt,"text_elements":[]}]})
                with self.lock:
                    if self.busy:
                        self.turn = result["turn"]["id"]
                return self.state()
            except Exception:
                with self.lock:
                    self.busy = False
                    self.turn = None
                    self.status = "Turn failed"
                raise

    def _event(self, msg, gen):
        method, p = msg.get("method"), msg.get("params") or {}
        with self.lock:
            if gen != self.generation:
                return
            if method == "local/denied":
                self.status = "Interactive action denied"
                return
            if not self.thread or p.get("threadId") != self.thread:
                return
            if method == "turn/started" and self.busy:
                self.turn = p.get("turn",{}).get("id")
                return
            if not self.busy or (self.turn and p.get("turnId",p.get("turn",{}).get("id")) != self.turn):
                return
            if method in ("item/agentMessage/delta", "item/completed"):
                item = p.get("item", {})
                if method == "item/completed" and item.get("type") != "agentMessage":
                    return
                ident = p.get("itemId", item.get("id"))
                text = p.get("delta") if method.endswith("/delta") else item.get("text")
                if not ident or not isinstance(text,str):
                    return
                old = next((m for m in self.messages if m.get("id")==ident),None)
                if old is None:
                    old = {"role":"assistant","text":"","id":ident}
                    self.messages.append(old)
                old["text"] = ((old["text"]+text) if method.endswith("/delta") else text)[:100000]
            elif method == "item/started":
                item = p.get("item", {})
                if item.get("type") == "mcpToolCall":
                    self.status = "Using research tool"
            elif method == "turn/completed":
                self.status = {"completed":"Completed","interrupted":"Interrupted","failed":"Turn failed"}.get(p.get("turn",{}).get("status"),"Finished")
                self.busy = False
                self.turn = None

    def interrupt(self):
        with self.lock:
            if not self.busy or not self.turn:
                raise CodexError("There is no interruptible turn.")
            thread, turn = self.thread,self.turn
        self.rpc.request("turn/interrupt", {"threadId":thread,"turnId":turn})
        return self.state()

    def new_thread(self):
        with self.action, self.lock:
            if self.busy:
                raise CodexError("Stop or finish this turn before starting a new conversation.")
            self.thread = None
            self.turn = None
            self.messages = []
            return self.state()

    def close(self):
        with self.action:
            with self.lock:
                self.generation += 1
                rpc, self.rpc = self.rpc, None
                self.thread = self.turn = None
                self.connected = self.busy = False
                self.status = "Disconnected"
                self.messages = []
            if rpc:
                rpc.close()
