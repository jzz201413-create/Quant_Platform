"""Experimental local MCP interface; no unauthenticated remote endpoint."""
from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from typing import Any
from .plugin_security import guard_tool
from .demo import prepare_demo
from .plugin_app import register_ui,plugin_profile
from pydantic import Field
from typing import Annotated, Literal
from .datasets import DatasetSpec,DatasetStore,DailyBar,Observation,materialize_cn_profile,MAX_BATCH

def build_server(service,allow_start=False,port=8770,allow_ingest=False,plugin_dev=False,read_data=False,no_seal=False):
    server=FastMCP("Quant_Platform Research",host="127.0.0.1",port=port,streamable_http_path="/mcp",json_response=True,instructions=(
        "Historical quantitative research only. Reports may reject all strategies. "
         "Prefer sources with explicit provenance. Generated samples must be labeled synthetic. Do not invent missing observations. Only change data and run research when requested. Never use descriptive test results to tune. Never present a historical result as guaranteed future performance or personalized "
        "investment advice. No trade execution, orders or broker credentials are supported."))
    read=ToolAnnotations(readOnlyHint=True,destructiveHint=False,idempotentHint=True,openWorldHint=False)
    @server.tool(annotations=read,structured_output=True)
    @guard_tool(plugin_dev)
    def list_research_runs()->dict[str,Any]:
        """List local research workflow IDs and states."""
        return {"runs":service.list_runs()}
    @server.tool(annotations=read,structured_output=True)
    @guard_tool(plugin_dev)
    def get_workflow_status(run_id:str)->dict[str,Any]:
        """Get status and validated artifact IDs for one research workflow."""
        return service.status(run_id)
    @server.tool(annotations=read,structured_output=True)
    @guard_tool(plugin_dev)
    def get_factor_report(run_id:str,limit:int=15)->dict[str,Any]:
        """Retrieve bounded train-ranked factor IC, RankIC and coverage evidence."""
        return service.factor_report(run_id,limit)
    @server.tool(annotations=read,structured_output=True)
    @guard_tool(plugin_dev)
    def get_model_comparison(run_id:str)->dict[str,Any]:
        """Retrieve multi-factor model comparison across chronological splits."""
        return service.model_report(run_id)
    @server.tool(annotations=read,structured_output=True)
    @guard_tool(plugin_dev)
    def get_backtest_evidence(run_id:str)->dict[str,Any]:
        """Summarize validation-selected historical strategy results and risks, not investment advice."""
        return service.research_evidence(run_id)
    if plugin_dev:
        @server.tool(title="Research capabilities",annotations=read,structured_output=True)
        @guard_tool(plugin_dev)
        def get_research_capabilities()->dict[str,Any]:
            """Discover supported data schemas, execution markets and current permissions before planning research."""
            return {"data_schemas":["daily_ohlcv","numeric_observations"],"research_markets":["CN (Shanghai and Shenzhen, CNY, daily)"],"fundamentals":"Optional quarterly fund_ numeric observations with explicit period end and post-period available date",
                    "not_supported":["live quotes or orders","US/HK/crypto/futures backtest","automatic web scraping","personalized investment advice"],"data_writes_enabled":allow_ingest,
                    "research_start_enabled":allow_start,"network":"loopback local development only","warning":"Data write capability does not make the underlying observations authentic."}
        register_ui(server,service,read)
    if allow_ingest or read_data:
        store=DatasetStore(service.workspace)
        write=ToolAnnotations(readOnlyHint=False,destructiveHint=False,idempotentHint=False,openWorldHint=False)
        append=ToolAnnotations(readOnlyHint=False,destructiveHint=False,idempotentHint=True,openWorldHint=False)
        @server.tool(annotations=read,structured_output=True)
        @guard_tool(plugin_dev)
        def describe_dataset_schema(kind:Literal["daily_ohlcv","numeric_observations"])->dict[str,Any]:
            """Discover the exact allowed row structure before creating or writing a data snapshot."""
            model=DailyBar if kind=="daily_ohlcv" else Observation
            return {"kind":kind,"row_schema":model.model_json_schema(),"maximum_batch":MAX_BATCH,"warning":"Only write supplied, licensed or accurately sourced observations; if generated, label the dataset synthetic."}
        @server.tool(annotations=read,structured_output=True)
        @guard_tool(plugin_dev)
        def list_datasets()->dict[str,Any]:
            """List local data drafts and immutable snapshots. Data source is user-declared."""
            return {"datasets":store.list()}
        @server.tool(annotations=read,structured_output=True)
        @guard_tool(plugin_dev)
        def get_dataset_info(dataset_id:str,limit:int=5)->dict[str,Any]:
            """Get schema, lineage, row count and at most 20 actual stored rows."""
            return store.inspect(dataset_id,limit)
    if allow_ingest:
        @server.tool(annotations=write,structured_output=True)
        @guard_tool(plugin_dev)
        def create_dataset(spec:DatasetSpec)->dict[str,Any]:
            """Create a bounded draft. Supply actual provider citation, rights, timezone and as-of timestamp. Generated rows must be marked synthetic."""
            return store.create(spec)
        @server.tool(annotations=append,structured_output=True)
        @guard_tool(plugin_dev)
        def append_dataset_rows(dataset_id:str,rows:Annotated[list[dict[str,Any]],Field(min_length=1,max_length=MAX_BATCH)])->dict[str,Any]:
            """Append actual numeric observations or OHLCV, no inferred values. Duplicate exact rows are replay-safe; conflicts reject entire batch. Dates cannot exceed source snapshot."""
            return store.append(dataset_id,rows)
        if not no_seal:
            @server.tool(annotations=ToolAnnotations(readOnlyHint=False,destructiveHint=True,idempotentHint=True,openWorldHint=False),structured_output=True)
            @guard_tool(plugin_dev)
            def seal_dataset(dataset_id:str)->dict[str,Any]:
                """Irreversibly freeze a verified structural snapshot; request explicit user confirmation before sealing. No changes or deletes afterward. Returns hash, not proof that data is factually authentic."""
                return store.seal(dataset_id)
        @server.tool(annotations=write,structured_output=True)
        @guard_tool(plugin_dev)
        def register_cn_research_profile(dataset_id:str,profile_id:str,segments:dict[str,list[str]],calendar:Annotated[list[str],Field(min_length=1,max_length=5500)],benchmark_id:str,fundamental_id:str|None=None)->dict[str,Any]:
            """Create an A-share daily research profile from sealed raw/QFQ, explicit calendar, benchmark, and optionally sealed quarterly fund_ observations with actual availability dates. Other markets rejected."""
            return materialize_cn_profile(store,service.workspace,dataset_id,profile_id,segments,calendar,benchmark_id,fundamental_id)
    if allow_ingest and plugin_dev:
        @server.tool(title="Prepare synthetic research demo",annotations=ToolAnnotations(readOnlyHint=False,destructiveHint=False,idempotentHint=False,openWorldHint=False),structured_output=True)
        @guard_tool(plugin_dev)
        def prepare_synthetic_demo()->dict[str,Any]:
            """Create a clearly labeled synthetic dataset and a registered profile. Only for an explicitly requested demonstration or software test; never actual financial evidence. Does not start research."""
            return prepare_demo(service)
    if allow_start or read_data:
        @server.tool(annotations=read,structured_output=True)
        @guard_tool(plugin_dev)
        def list_research_profiles()->dict[str,Any]:
            """List locally registered and owner-prepared research profile IDs."""
            return {"profiles":service.list_profiles()}
    if allow_start:
        @server.tool(annotations=ToolAnnotations(readOnlyHint=False,destructiveHint=False,idempotentHint=False,openWorldHint=False),structured_output=True)
        @guard_tool(plugin_dev)
        def start_research_workflow(profile_id:str,request_id:str|None=None)->dict[str,Any]:
            """Start one additive local computation using an existing registered profile. Supply a unique request_id per user-approved run and reuse it on network retries. No trades or external data transfers."""
            if plugin_dev:plugin_profile(service,profile_id)
            return service.start(profile_id,request_id)
    return server
