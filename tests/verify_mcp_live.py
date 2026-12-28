"""Optional protocol-level test against a completed local run."""
import asyncio
import sys
import json
from pathlib import Path
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

async def main():
    root=Path(sys.argv[1]).resolve()
    run=sys.argv[2]
    params=StdioServerParameters(command=sys.executable,args=["-m","quant_platform.cli","--workspace",str(root),"mcp"])
    async with stdio_client(params) as (read,write):
        async with ClientSession(read,write) as session:
            await session.initialize()
            tools=await session.list_tools()
            names={t.name for t in tools.tools}
            assert names=={"list_research_runs","get_workflow_status","get_factor_report","get_model_comparison","get_backtest_evidence"}
            for tool in sorted(names):
                result=await session.call_tool(tool,{} if tool=="list_research_runs" else {"run_id":run})
                assert not result.isError, result
                data=result.structuredContent or json.loads(result.content[0].text)
                assert data is not None
                if tool=="get_backtest_evidence":
                    print(json.dumps({"status":data["status"],"test_evaluated":data["test_evaluated"],"candidate_count":data["candidate_count"]}))
                print("PASS",tool)
            result=await session.call_tool("get_backtest_evidence",{"run_id":"../bad"})
            assert result.isError
            print("PASS invalid run rejected")
if __name__=="__main__":asyncio.run(main())
