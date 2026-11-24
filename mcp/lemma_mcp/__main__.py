"""Command line entry point: ``lemma-mcp`` or ``python -m lemma_mcp``.

stdio (the default) is for hosts that start the server themselves: Claude Code, Claude
Desktop, Codex and Gemini CLI. ``--transport streamable-http`` serves MCP over HTTP.

Nothing may be printed to stdout in stdio mode (it carries the protocol), so diagnostics go
to stderr.
"""

import argparse
import sys
from collections.abc import Sequence

from lemma_mcp import __version__
from lemma_mcp.config import Config, ConfigError
from lemma_mcp.server import build_server


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="lemma-mcp",
        description="MCP server for Lemma. Configure with LEMMA_API_URL and LEMMA_TOKEN.",
    )
    parser.add_argument("--transport", choices=["stdio", "streamable-http"], default="stdio")
    parser.add_argument("--host", default="127.0.0.1", help="streamable-http bind address")
    parser.add_argument("--port", type=int, default=8765, help="streamable-http port")
    parser.add_argument("--path", default="/mcp", help="streamable-http URL path")
    parser.add_argument("--version", action="version", version=f"lemma-mcp {__version__}")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        config = Config.from_env()
    except ConfigError as exc:
        print(f"lemma-mcp: configuration error: {exc}", file=sys.stderr)
        return 2
    server = build_server(config)
    auth = "with token" if config.token else "no token (dev auth mode)"
    print(
        f"lemma-mcp {__version__}: API {config.api_url}, {auth}, transport {args.transport}",
        file=sys.stderr,
    )
    if args.transport == "stdio":
        server.run("stdio")
    else:
        server.run(
            "streamable-http", host=args.host, port=args.port, streamable_http_path=args.path
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
