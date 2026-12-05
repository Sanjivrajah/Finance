import argparse
import asyncio
import json
from pathlib import Path
from shutil import copytree, ignore_patterns
from tempfile import TemporaryDirectory

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.client.streamable_http import streamable_http_client


async def check_greeting(session: ClientSession) -> None:
    initialized = await session.initialize()
    assert initialized.server_info.name == "finance"

    tools = (await session.list_tools()).tools
    assert [tool.name for tool in tools] == ["say_hi"]
    assert tools[0].annotations and tools[0].annotations.read_only_hint

    greeting = await session.call_tool("say_hi", {})
    assert not greeting.is_error, greeting.content
    assert greeting.structured_content == {"message": "Hi Chuan Zhe!"}


async def smoke_test(plugin: Path) -> None:
    config = json.loads((plugin / "mcp.json").read_text(encoding="utf-8"))
    server = config["mcpServers"]["finance"]
    assert server["type"] == "stdio"
    launch = StdioServerParameters(
        command=server["command"],
        args=[arg.replace("${PLUGIN_ROOT}", str(plugin)) for arg in server["args"]],
        cwd=server["cwd"].replace("${PLUGIN_ROOT}", str(plugin)),
    )

    async with stdio_client(launch) as (read, write):
        async with ClientSession(read, write, read_timeout_seconds=30) as session:
            await check_greeting(session)


async def check_http(url: str) -> None:
    async with streamable_http_client(url) as (read, write):
        async with ClientSession(read, write, read_timeout_seconds=30) as session:
            await check_greeting(session)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Check the Finance MCP greeting.")
    parser.add_argument("--url", help="Test a Streamable HTTP endpoint instead of the local plugin.")
    args = parser.parse_args()
    if args.url:
        asyncio.run(check_http(args.url))
    else:
        source = Path(__file__).resolve().parents[1]
        with TemporaryDirectory(prefix="finance-plugin-") as directory:
            plugin = Path(directory) / "finance"
            copytree(source, plugin, ignore=ignore_patterns(".venv", "__pycache__"))
            asyncio.run(smoke_test(plugin))
    print("Finance MCP returned: Hi Chuan Zhe!")
