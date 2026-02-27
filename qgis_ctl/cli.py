"""CLI entry point for qgis-ctl."""

import argparse
import json
import sys

from .client import QgisClient


def _print_json(data):
    print(json.dumps(data, indent=2, ensure_ascii=False, default=str))


def _run(client: QgisClient, cmd: str, params: dict | None = None):
    try:
        resp = client.send(cmd, params)
    except ConnectionRefusedError:
        print(
            "Error: Cannot connect to QGIS. "
            "Make sure QGIS is running and the QGIS Auto plugin server is started.",
            file=sys.stderr,
        )
        sys.exit(1)
    except Exception as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)

    if resp.get("status") == "error":
        print(f"QGIS error: {resp.get('message')}", file=sys.stderr)
        sys.exit(1)

    _print_json(resp.get("result"))


def main():
    parser = argparse.ArgumentParser(
        prog="qgis-ctl",
        description="Control QGIS from the command line",
    )
    parser.add_argument("--host", default="localhost")
    parser.add_argument("--port", type=int, default=9876)
    parser.add_argument("--timeout", type=int, default=30, help="Socket timeout (sec)")

    sub = parser.add_subparsers(dest="command")

    # ping
    p = sub.add_parser("ping", help="Check connection to QGIS")
    p.set_defaults(func=lambda a, c: _run(c, "ping"))

    # exec
    p = sub.add_parser("exec", help="Execute arbitrary PyQGIS code")
    p.add_argument("code", help="Python code to execute")
    p.set_defaults(func=lambda a, c: _run(c, "exec", {"code": a.code}))

    # widget
    wp = sub.add_parser("widget", help="GUI widget operations")
    wsp = wp.add_subparsers(dest="widget_cmd")

    p = wsp.add_parser("tree", help="Dump widget tree")
    p.add_argument("--max-depth", type=int, default=3)
    p.add_argument("--all", action="store_true", help="Include invisible widgets")
    p.add_argument("--dialogs", action="store_true", help="Only show open dialogs")
    p.set_defaults(
        func=lambda a, c: _run(
            c, "widget.tree",
            {"max_depth": a.max_depth, "visible_only": not a.all,
             "root": "dialogs" if a.dialogs else None},
        )
    )

    p = wsp.add_parser("actions", help="List all menu/toolbar actions")
    p.add_argument("--filter", help="Filter by text")
    p.set_defaults(
        func=lambda a, c: _run(
            c, "widget.actions", {"filter": a.filter} if a.filter else {}
        )
    )

    p = wsp.add_parser("find", help="Find widgets by text/class/name")
    p.add_argument("--text", help="Match by visible text")
    p.add_argument("--class", dest="class_name", help="Match by class name")
    p.add_argument("--name", help="Match by objectName")
    p.add_argument("--all", action="store_true", help="Include invisible")
    p.set_defaults(
        func=lambda a, c: _run(
            c, "widget.find",
            {"text": a.text, "class_name": a.class_name,
             "name": a.name, "visible_only": not a.all},
        )
    )

    p = wsp.add_parser("click", help="Click a widget or trigger an action")
    p.add_argument("--text", help="Find by visible text")
    p.add_argument("--name", help="Find by objectName")
    p.add_argument("--action", dest="action_path", help="Trigger action by menu path")
    p.set_defaults(
        func=lambda a, c: _run(
            c, "widget.click",
            {"text": a.text, "name": a.name, "action_path": a.action_path},
        )
    )

    p = wsp.add_parser("fill", help="Set value on an input widget")
    p.add_argument("value", help="Value to set")
    p.add_argument("--name", help="Find by objectName")
    p.add_argument("--text", help="Find by placeholder text")
    p.add_argument("--class", dest="class_name", help="Find by class name")
    p.set_defaults(
        func=lambda a, c: _run(
            c, "widget.fill",
            {"value": a.value, "name": a.name, "text": a.text, "class_name": a.class_name},
        )
    )

    p = wsp.add_parser("check", help="Set checkbox/radio state")
    p.add_argument("--name", help="Find by objectName")
    p.add_argument("--text", help="Find by label text")
    p.add_argument("--uncheck", action="store_true", help="Uncheck instead")
    p.set_defaults(
        func=lambda a, c: _run(
            c, "widget.check",
            {"name": a.name, "text": a.text, "checked": not a.uncheck},
        )
    )

    p = wsp.add_parser("dialogs", help="List open dialogs")
    p.set_defaults(func=lambda a, c: _run(c, "widget.dialogs"))

    wp.set_defaults(func=lambda a, c: wp.print_help())

    # parse & run
    args = parser.parse_args()

    if not args.command:
        parser.print_help()
        sys.exit(0)

    client = QgisClient(host=args.host, port=args.port, timeout=args.timeout)

    if hasattr(args, "func"):
        args.func(args, client)
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
