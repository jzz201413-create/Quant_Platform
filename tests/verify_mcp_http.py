"""Test local streamable HTTP with a known completed run."""
import asyncio
import sys
import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

async def main():
    async with httpx.AsyncClient(trust_env=False,timeout=20) as client, streamable_http_client("http://127.0.0.1:8770/mcp",http_client=client) as (read,write,_):
        async with ClientSession(read,write) as session:
            await session.initialize()
            assert len((await session.list_tools()).tools)==5
            r=await session.call_tool("get_backtest_evidence",{"run_id":sys.argv[1]})
            assert not r.isError and r.structuredContent["test_evaluated"] is False
            print("PASS streamable HTTP /mcp initialized; five read-only tools and structured evidence")
if __name__=="__main__":asyncio.run(main())
