"""Expose the harness's bounded workspace tools over local MCP HTTP."""
from __future__ import annotations

import argparse
from pathlib import Path

from mcp.server.fastmcp import FastMCP

from local_ai_tools import WorkspaceTools
from local_web_tools import PublicWebTools


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, default=Path(__file__).parent / "work")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--allow-write", action="store_true", help="Expose create/edit tools")
    parser.add_argument("--allow-overwrite", action="store_true", help="Allow replacing existing files")
    parser.add_argument("--allow-web", action="store_true", help="Expose public-web search and page reading")
    parser.add_argument("--allow-download", action="store_true", help="Allow bounded document downloads into workspace/downloads")
    args = parser.parse_args()
    if args.allow_overwrite and not args.allow_write:
        parser.error("--allow-overwrite requires --allow-write")
    if args.allow_download and not args.allow_web:
        parser.error("--allow-download requires --allow-web")

    root = args.workspace.expanduser().resolve()
    tools = WorkspaceTools(root, allow_write=args.allow_write, allow_overwrite=args.allow_overwrite)
    web = PublicWebTools(root) if args.allow_web else None
    mcp = FastMCP("Local AI Harness", host=args.host, port=args.port)

    @mcp.tool()
    def calculate(expression: str) -> str:
        """Evaluate a bounded numeric arithmetic expression."""
        return tools.dispatch("calculate", {"expression": expression})

    @mcp.tool()
    def list_workspace(path: str = ".") -> str:
        """List visible files and folders inside the selected workspace."""
        return tools.dispatch("list_workspace", {"path": path})

    @mcp.tool()
    def search_workspace(query: str, path: str = ".", case_sensitive: bool = False) -> str:
        """Search workspace text files for a literal string."""
        return tools.dispatch("search_workspace", {"query": query, "path": path, "case_sensitive": case_sensitive})

    @mcp.tool()
    def read_file(path: str, start_line: int | None = None, end_line: int | None = None) -> str:
        """Read a workspace text file with optional line bounds."""
        params = {"path": path}
        if start_line is not None:
            params["start_line"] = start_line
        if end_line is not None:
            params["end_line"] = end_line
        return tools.dispatch("read_file", params)

    if args.allow_write:
        @mcp.tool()
        def write_file(path: str, content: str) -> str:
            """Create a new workspace file; replacing files requires --allow-overwrite."""
            return tools.dispatch("write_file", {"path": path, "content": content})

        @mcp.tool()
        def edit_file(path: str, old_text: str, new_text: str, replace_all: bool = False) -> str:
            """Edit exact text in a workspace file; replacing requires --allow-overwrite."""
            return tools.dispatch("edit_file", {"path": path, "old_text": old_text, "new_text": new_text,
                                                 "replace_all": replace_all})

    if web:
        @mcp.tool()
        def search_web(query: str, max_results: int = 5) -> str:
            """Search the public web for current information and return result titles and source URLs."""
            return web.search(query, max_results)

        @mcp.tool()
        def read_webpage(url: str) -> str:
            """Read text from a public webpage. Only public HTTP/HTTPS hosts are allowed."""
            return web.read_page(url)

        if args.allow_download:
            @mcp.tool()
            def download_document(url: str) -> str:
                """Download a supported document (max 25 MiB) into workspace/downloads; existing files are never replaced."""
                return web.download(url)

    print(f"Local AI Harness MCP listening at http://{args.host}:{args.port}/mcp; workspace={root}; web={bool(web)}; downloads={args.allow_download}", flush=True)
    mcp.run(transport="streamable-http")


if __name__ == "__main__":
    main()
