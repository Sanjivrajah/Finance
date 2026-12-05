"""Write the local Ask Jer plugin's MCP connection before installing it in Codex."""

import argparse
import json
from pathlib import Path
from urllib.parse import urlsplit


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url", help="Public HTTPS /mcp endpoint of the authenticated Ask Jer service")
    endpoint = parser.parse_args().url
    try:
        url = urlsplit(endpoint)
        _ = url.port  # Validate the optional port.
        valid = (
            url.scheme == "https" and url.hostname and url.path == "/mcp"
            and url.username is None and url.password is None
            and not any(char in endpoint for char in "?#{}\\")
            and not any(character.isspace() or not character.isprintable() for character in endpoint)
        )
    except ValueError:
        valid = False
    if not valid:
        parser.error("Supply an HTTPS URL ending in /mcp without credentials, query parameters, or a fragment.")

    config = {
        "$schema": "https://agent-plugins.org/schemas/1.0.0/mcp.schema.json",
        "mcpServers": {
            "ask-jer": {
                "type": "streamable-http",
                "url": endpoint,
            }
        },
    }
    destination = Path(__file__).resolve().parent / "ask-jer" / "mcp.json"
    destination.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")
    print(f"Configured {destination}")


if __name__ == "__main__":
    main()
