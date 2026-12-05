import argparse
import os

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations


server = MCPServer("finance")


@server.tool(annotations=ToolAnnotations(readOnlyHint=True))
def say_hi() -> dict[str, str]:
    """Say hi to Chuan Zhe."""
    return {"message": "Hi Chuan Zhe!"}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run the Finance MCP greeting demo.")
    parser.add_argument("--http", action="store_true", help="Serve Streamable HTTP at /mcp.")
    args = parser.parse_args()
    if args.http:
        server.run(
            transport="streamable-http",
            host="0.0.0.0",
            port=int(os.environ.get("PORT", "8000")),
            stateless_http=True,
            json_response=True,
        )
    else:
        server.run(transport="stdio")
