"""Serve the workspace, submit an API task, or inspect a portable task locally."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from pydantic import ValidationError

from . import __version__
from .data_rules import prepare_rules
from .extensions import Registry
from .tasks import MAX_UPLOAD, Candidate, Issue, export_task, import_task, text_of
from .workflow import Workflow


def main():
    cli = argparse.ArgumentParser(prog="asterion", description="Asterion Studio · 任务工作台")
    cli.add_argument("--version", action="version", version=__version__)
    sub = cli.add_subparsers(dest="command")
    serve = sub.add_parser("serve", help="Start a local workspace")
    serve.add_argument("--port", type=int, default=8787)
    serve.add_argument("--open", action="store_true")
    serve.add_argument(
        "--external-executors",
        action="store_true",
        help="Also allow MCP/manual handoffs and trusted solver plugins to produce candidates",
    )
    serve.add_argument(
        "--plugin",
        action="append",
        default=[],
        metavar="MODULE",
        help="Load a trusted installed Python extension module",
    )
    serve.add_argument("--home", type=Path, help="Workspace directory outside your source tree")
    run = sub.add_parser(
        "run", help="Submit a task to the configured workspace model API", allow_abbrev=False
    )
    run.add_argument("file", type=Path, help="JSON, ZIP, Markdown or TXT task")
    run.add_argument("--home", type=Path, help="Workspace used by asterion serve")
    run.add_argument("--extension", metavar="KEY@VERSION", help="Enabled assessment plugin")
    run.add_argument(
        "--max-requests", type=int, metavar="N", help="Refuse a task whose budget exceeds N"
    )
    run.add_argument(
        "--request-id", help="Reuse the original 32 lowercase hex digits to retry a submission"
    )
    run.add_argument(
        "--yes", action="store_true", help="Approve submission without an interactive prompt"
    )
    run.add_argument(
        "--allow-execution",
        action="store_true",
        help="Explicitly approve a tool-enabled task with --yes",
    )
    bridge = sub.add_parser("mcp", help="Run the optional stdio bridge to a running workspace")
    bridge.add_argument("--home", type=Path, help="Workspace used by asterion serve")
    shutdown = sub.add_parser("stop", help="Stop this local workspace")
    shutdown.add_argument("--home", type=Path)
    for name in ("check", "pack", "evaluate", "solve"):
        p = sub.add_parser(name)
        p.add_argument("file", type=Path)
        if name in ("pack", "evaluate"):
            p.add_argument("output", type=Path)
        if name in {"evaluate", "solve"}:
            p.add_argument(
                "--plugin", action="append", default=[], metavar="MODULE", required=name == "solve"
            )
            p.add_argument(
                "--extension", metavar="KEY@VERSION", help="Choose among several trusted extensions"
            )
    sub.add_parser("schema")
    args = cli.parse_args()
    if args.command == "run":
        from .submit import submit

        try:
            ticket = submit(
                args.file,
                home=args.home,
                extension=args.extension,
                max_requests=args.max_requests,
                request_id=args.request_id,
                yes=args.yes,
                allow_execution=args.allow_execution,
            )
        except Issue as exc:
            cli.error(str(exc))
        print(json.dumps(ticket))
        return
    if args.command == "mcp":
        try:
            from .bridge import start
        except ModuleNotFoundError as exc:
            if exc.name != "mcp":
                raise
            cli.error('MCP support is optional. Install with python -m pip install ".[mcp]"')
        start(args.home)
        return
    if args.command == "schema":
        from .tasks import Task

        print(json.dumps(Task.model_json_schema(), ensure_ascii=False, indent=2))
        return
    if args.command in ("check", "pack", "evaluate", "solve"):
        try:
            with args.file.open("rb") as f:
                task = import_task(args.file.name, f.read(MAX_UPLOAD + 1))
            if args.command in {"evaluate", "solve"}:
                reg = Registry(modules=args.plugin)
                selected = args.extension
                if not selected and args.plugin:
                    if len(reg.by_id) != 1:
                        raise Issue("需要选择一个已注册的插件版本，请使用 --extension KEY@VERSION。")
                    selected = next(iter(reg.by_id))
                extension = reg.resolve(selected)
                flow = Workflow(task, extension=extension, local=args.command == "solve")
            if args.command == "solve":
                winner = flow.run_local()
                versions = flow.versions
                print(
                    json.dumps(
                        {
                            "passed": winner["ok"],
                            "best": winner,
                            "rounds": len(versions),
                            "max_rounds": task.rounds if task.mode == "review" else 1,
                            "iterations": [v["iteration"] for v in versions if "iteration" in v],
                            "stop_reason": flow.stop_reason,
                            "metrics": [r["metric"] for r in versions],
                        },
                        ensure_ascii=False,
                    )
                )
                if not winner["ok"]:
                    raise SystemExit(1)
                return
            if args.command == "evaluate":
                with args.output.open("rb") as f:
                    text = text_of(f.read(MAX_UPLOAD + 1))
                if len(text) > 120000:
                    raise Issue("结果不能超过 120,000 个字符。")
                candidate = Candidate(task=task, output=text)
                report = flow.inspect_output(candidate.output)
                print(
                    json.dumps(
                        {
                            k: report[k]
                            for k in ("passed", "checks", "facts", "metric", "evidence", "unchecked")
                        },
                        ensure_ascii=False,
                    )
                )
                if not report["passed"]:
                    raise SystemExit(1)
                return
            if args.command == "check":
                prepare_rules(task)
                if task.execution and task.execution.kind == "ml":
                    from .training import split

                    split(task)
            if args.command == "pack":
                blob = export_task(task)
                with args.output.open("xb") as f:
                    f.write(blob)
            print(
                json.dumps(
                    {
                        "valid": True,
                        "mode": task.mode,
                        "format": task.format,
                        "materials": len(task.files),
                        "data_rules": len(task.data_rules),
                        "max_calls": task.limit(),
                    },
                    ensure_ascii=False,
                )
            )
        except (ValidationError, ImportError):
            cli.error("请检查结果文本、插件模块和依赖。")
        except (Issue, OSError) as e:
            print(str(e), file=sys.stderr)
            raise SystemExit(2) from None
        return
    port = getattr(args, "port", 8787)
    if not 1 <= port <= 65535:
        cli.error("invalid port")
    from .service import serve as start_service
    from .service import stop

    if args.command == "stop":
        stop(args.home)
    else:
        try:
            start_service(
                port,
                getattr(args, "home", None),
                getattr(args, "open", False),
                getattr(args, "plugin", ()),
                external_executors=getattr(args, "external_executors", False),
            )
        except (Issue, ImportError) as exc:
            cli.error(str(exc) if isinstance(exc, Issue) else "无法导入插件，请检查模块名和依赖。")


if __name__ == "__main__":
    main()
