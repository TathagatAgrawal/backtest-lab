"""Command-line entry point: ``backtest-lab serve``."""

from __future__ import annotations

import argparse
import webbrowser


def main() -> None:
    """Parse arguments and run the requested command."""
    parser = argparse.ArgumentParser(prog="backtest-lab", description="Stratify backtesting app (working name).")
    sub = parser.add_subparsers(dest="cmd", required=True)
    serve = sub.add_parser("serve", help="Run the API and web GUI.")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8765)
    serve.add_argument("--open", action="store_true", help="Open the GUI in a browser.")
    args = parser.parse_args()
    if args.cmd == "serve":
        import uvicorn

        from backtest_lab.api.app import create_app

        if args.open:
            webbrowser.open(f"http://{args.host}:{args.port}/")
        uvicorn.run(create_app(), host=args.host, port=args.port, log_level="info")


if __name__ == "__main__":
    main()
