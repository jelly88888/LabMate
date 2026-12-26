"""使用官方 SDK 启动真实子进程，验证指定 DSP 教学案例。"""

import asyncio
import json
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def check(root: Path):
    server = StdioServerParameters(
        command=sys.executable,
        args=["-m", "labmate.mcp_server", "--course", "dsp", "--job", "01"],
        cwd=root,
    )
    async with stdio_client(server) as (read, write), ClientSession(read, write) as client:
        await client.initialize()
        tools = await client.list_tools()
        names = [t.name for t in tools.tools]
        assert len(names) == 10 and "shell" not in names

        async def call(name, ok=True, **args):
            result = await client.call_tool(name, args)
            assert result.isError != ok, result.content
            data = json.loads(result.content[0].text)
            assert data["ok"] == ok
            return data["data"] if ok else data["error"]

        assert (await call("list_courses"))["courses"][0]["id"] == "dsp"
        assert "invalid_parameters" in await call("read_evidence", False, path="../secret")
        assert await call("read_evidence", False, document_id="outside") == "unknown_document"
        docs = (await call("list_materials"))["documents"]
        await call("search_knowledge", query="频率间隔")
        evidence = []
        for d in docs:
            action = "inspect_source_code" if d["source_type"] == "source_code" else "read_evidence"
            result = await call(action, document_id=d["document_id"])
            evidence.extend(e["evidence_id"] for e in result["evidence"])
        await call("check_requirements")
        assert not (await call("check_conflicts"))["conflicts"]
        result = await call(
            "calculate_fft_spacing", sample_rate_hz=500, fft_points=20822, evidence_ids=evidence
        )
        assert abs(result["spacing_hz"] - 500 / 20822) < 1e-10
        assert (await call("generate_report"))["draft"]
        assert (await call("validate_citations"))["valid_ids"]
        return {"tools": names, "spacing_hz": result["spacing_hz"]}


if __name__ == "__main__":
    print(asyncio.run(check(Path.cwd())))
