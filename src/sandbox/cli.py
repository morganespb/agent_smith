import argparse
import ast
import codeop
import sys
from contextlib import ExitStack
from pydantic import ValidationError
from models import SandboxConfig
from sandbox.mcp_client import McpConnection, McpError
from sandbox.sandbox import Sandbox, SandboxError

EXIT_COMMANDS = {"exit", "exit()", "quit", "quit()"}


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="sandbox", description="Interactive sandbox")
    parser.add_argument("config", nargs="?", help="sandbox JSON config (SandboxConfig)")
    transport = parser.add_mutually_exclusive_group()
    transport.add_argument(
        "--mcp-stdio", metavar="CMD", help='MCP server command, e.g. "python mcp_tools_mbpp.py"'
    )
    transport.add_argument("--mcp-server", metavar="URL", help="MCP server URL (streamable HTTP)")
    return parser.parse_args(argv)


def read_block() -> str | None:
    lines: list[str] = []
    while True:
        try:
            line = input("... " if lines else ">>> ")
        except EOFError:
            print()
            return "\n".join(lines) if lines else None
        lines.append(line)
        source = "\n".join(lines)
        try:
            complete = codeop.compile_command(source, "<sandbox>", "exec")
        except (SyntaxError, ValueError, OverflowError):
            return source
        if complete is not None:
            return source


def split_statements(source: str) -> list[str]:
    """Piped input: one entry per top-level statement, like typing them one by one.
    A statement that times out or crashes the worker doesn't stop the next ones."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return [source]  # run as is: the sandbox reports the syntax error
    lines = source.splitlines()
    entries = []
    for node in tree.body:
        first = min([node.lineno] + [d.lineno for d in getattr(node, "decorator_list", [])])
        entries.append("\n".join(lines[first - 1 : node.end_lineno]))
    return entries


def run_entry(sandbox: Sandbox, source: str) -> bool:
    """Runs one entry and prints its result. Returns False when the sandbox must quit."""
    if source.strip() in EXIT_COMMANDS:
        return False
    try:
        result = sandbox.execute(source)
    except KeyboardInterrupt:  # Ctrl-C pressed, or raised by the code
        print("\nKeyboardInterrupt")
        return True
    except SystemExit:  # raised by the code: quit, like the Python REPL
        return False
    print(result.output, end="" if result.output.endswith("\n") else "\n")
    if result.final_answer is not None:
        print(f"[final_answer] {result.final_answer}")
    return True


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        config = SandboxConfig.from_json_file(args.config) if args.config else SandboxConfig()
    except (OSError, ValueError, ValidationError) as error:
        print(f"sandbox: invalid config {args.config}: {error}", file=sys.stderr)
        return 1

    with ExitStack() as stack:
        mcp = None
        try:
            if args.mcp_stdio:
                mcp = stack.enter_context(McpConnection.stdio(args.mcp_stdio))
            elif args.mcp_server:
                mcp = stack.enter_context(McpConnection.http(args.mcp_server))
            sandbox = stack.enter_context(Sandbox(config, mcp))
        except (McpError, SandboxError, OSError) as error:
            print(f"sandbox: {error}", file=sys.stderr)
            return 1
        print(sandbox.manual())
        if not sys.stdin.isatty():  # piped script: cat test.py | uv run sandbox
            for entry in split_statements(sys.stdin.read()):
                if not run_entry(sandbox, entry):
                    break
            return 0
        print("\nType exit or press Ctrl-D to quit.")
        while True:
            try:
                source = read_block()
            except KeyboardInterrupt:
                print("\nKeyboardInterrupt")
                continue
            if source is None:
                return 0
            if source.strip() and not run_entry(sandbox, source):
                return 0


if __name__ == "__main__":
    sys.exit(main())
