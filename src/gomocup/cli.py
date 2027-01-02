"""Unified command-line interface for the `gomocup` package."""

import argparse
import json
import sys

from gomocup import __version__
from gomocup.judge.engine_selector import ISA_RANK, detect_cpu_isa, parse_exe_suffixes


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="gomocup",
        description="Gomocup official Python toolkit CLI",
    )
    sub = parser.add_subparsers(dest="command")

    sub.add_parser("version", help="Print the installed gomocup package version")

    isa_parser = sub.add_parser(
        "cpu-isa", help="Show detected x86 SIMD instruction sets on this machine"
    )
    isa_parser.add_argument(
        "--json", action="store_true", help="Output detected ISA flags as JSON"
    )

    suffix_parser = sub.add_parser(
        "check-suffix",
        help="Validate one or more engine executable filenames against the suffix standard",
    )
    suffix_parser.add_argument("filenames", nargs="+", help="Executable filename(s)")
    suffix_parser.add_argument("--json", action="store_true", help="Output as JSON")

    test_parser = sub.add_parser(
        "test-zip",
        help="Validate engine submission ZIP archive(s) (same as `gomocup-test-zip`)",
        add_help=False,
    )
    test_parser.add_argument("args", nargs=argparse.REMAINDER)

    from gomocup.bridge.renjucaffe import build_parser as build_rc_parser

    rc_parser = sub.add_parser(
        "renjucaffe",
        help="Connect a pipe-protocol AI engine to Renju Caffe (Gomocup Unlimited Swap2 bridge)",
    )
    build_rc_parser(rc_parser)

    srv_parser = sub.add_parser(
        "server",
        help="Launch the GomocupJudge tournament server (with built-in live web viewer)",
    )
    srv_parser.add_argument("tournament", help="Tournament config name (without .txt)")
    srv_parser.add_argument("port", type=int, help="TCP port to listen on")
    srv_parser.add_argument(
        "--server-dir",
        help="Path to the server/ directory containing server.py (default: ./server)",
    )
    srv_parser.add_argument(
        "--web-host",
        default="127.0.0.1",
        help="Web dashboard bind host (default: 127.0.0.1; use 0.0.0.0 for LAN)",
    )
    srv_parser.add_argument(
        "--web-port",
        type=int,
        default=8080,
        help="Web dashboard port (default: 8080)",
    )
    srv_parser.add_argument(
        "--no-web",
        action="store_true",
        help="Disable the built-in live web dashboard",
    )
    srv_parser.add_argument(
        "--live-url",
        help="Optional Gomocup Live v2 base URL (e.g. https://live.gomocup.org)",
    )
    srv_parser.add_argument(
        "--live-token",
        help="Optional Gomocup Live v2 Bearer token (or set GOMOCUP_LIVE_TOKEN)",
    )
    srv_parser.add_argument(
        "--season-year",
        type=int,
        help="Optional season year for Gomocup Live sync (e.g. 2027)",
    )
    srv_parser.add_argument(
        "--dry-run", action="store_true", help="Print launch command without starting"
    )

    ui_parser = sub.add_parser(
        "ui",
        help="Launch the visual web studio to configure/start server & clients and view games",
    )
    ui_parser.add_argument(
        "--server-dir",
        help="Path to server/ directory (default: ./server)",
    )
    ui_parser.add_argument(
        "--client-script",
        help="Path to client.py (default: ./client/client.py)",
    )
    ui_parser.add_argument(
        "--web-host",
        default="127.0.0.1",
        help="Web UI bind host (default: 127.0.0.1)",
    )
    ui_parser.add_argument(
        "--web-port",
        type=int,
        default=8080,
        help="Web UI port (default: 8080)",
    )
    ui_parser.add_argument(
        "--no-open",
        action="store_true",
        help="Do not automatically open the browser",
    )

    cli_parser = sub.add_parser(
        "clients",
        help="Launch one or more GomocupJudge clients with CPU affinity binding",
    )
    cli_parser.add_argument(
        "--host", default="localhost", help="Server host/IP (default: localhost)"
    )
    cli_parser.add_argument(
        "--port", type=int, default=50007, help="Server port (default: 50007)"
    )
    cli_parser.add_argument(
        "-n", "--count", type=int, default=1, help="Number of clients to launch (default: 1)"
    )
    cli_parser.add_argument(
        "--dir",
        dest="base_dir",
        help="Base working directory (clients use client_0, client_1, ... when count > 1)",
    )
    cli_parser.add_argument(
        "--client-script",
        help="Path to client.py (default: ./client/client.py)",
    )
    cli_parser.add_argument(
        "--affinity",
        choices=("auto", "none"),
        default="auto",
        help="CPU affinity mode (default: auto)",
    )
    cli_parser.add_argument(
        "--cores",
        help="Explicit CPU cores to allocate (e.g. '0,2,4,6' or '0-7')",
    )
    cli_parser.add_argument(
        "--cores-per-client",
        type=int,
        default=1,
        help="Number of CPU cores bound to each client (default: 1)",
    )
    cli_parser.add_argument(
        "--allow-oversubscribe",
        action="store_true",
        help="Allow wrapping core assignments if count * cores-per-client > available cores",
    )
    cli_parser.add_argument("--rule", help="Optional special rule passed to client.py (e.g. swap2)")
    cli_parser.add_argument(
        "--blacklist", help="Optional comma-separated engine blacklist passed to client.py"
    )
    cli_parser.add_argument(
        "--debug", action="store_true", help="Enable debug logging on all clients"
    )
    cli_parser.add_argument(
        "--stagger",
        type=float,
        default=0.2,
        help="Delay in seconds between launching consecutive clients (default: 0.2)",
    )
    cli_parser.add_argument(
        "--dry-run", action="store_true", help="Print launch plan without starting"
    )

    args = parser.parse_args(argv)

    if args.command == "version":
        print(__version__)
        return

    if args.command == "cpu-isa":
        isa = sorted(
            detect_cpu_isa(), key=lambda x: ISA_RANK.get(x, 0), reverse=True
        )
        if args.json:
            print(json.dumps({"cpu_isa": isa}))
        else:
            print(", ".join(isa) if isa else "generic only")
        return

    if args.command == "check-suffix":
        results = [parse_exe_suffixes(name) for name in args.filenames]
        if args.json:
            print(json.dumps(results, indent=2))
        else:
            has_error = False
            for r in results:
                tags = [
                    f"{k}={r[k]}"
                    for k in ("rule", "size", "arch", "isa")
                    if r[k] is not None
                ]
                tag_str = ", ".join(tags) if tags else "generic"
                status = "canonical" if r["is_canonical"] else "non-canonical"
                print(
                    f"{r['filename']}: protocol={r['protocol']}, {tag_str} ({status})"
                )
                for err in r["errors"]:
                    has_error = True
                    print(f"  ERROR: {err}")
                for warn in r["warnings"]:
                    print(f"  WARNING: {warn}")
            if has_error:
                sys.exit(1)
        return

    if args.command == "test-zip":
        from gomocup.validator.cli import main as validator_main

        old_argv = sys.argv
        try:
            sys.argv = ["gomocup test-zip"] + args.args
            validator_main()
        finally:
            sys.argv = old_argv
        return

    if args.command == "renjucaffe":
        from gomocup.bridge.renjucaffe import RenjuCaffeBridge

        if not args.key:
            print(
                "Error: --key (or RENJUCAFFE_BOT_KEY environment variable) is required.",
                file=sys.stderr,
            )
            sys.exit(2)
        bridge = RenjuCaffeBridge(
            host=args.host,
            name=args.name,
            key=args.key,
            ai=args.ai,
            board_size=args.board_size,
            rule=args.rule,
            timeout_turn_ms=args.timeout_turn,
            timeout_match_ms=args.timeout_match,
            max_memory=args.max_memory,
            cwd=args.cwd,
            poll_interval=args.poll_interval,
        )
        try:
            bridge.run_forever()
        except KeyboardInterrupt:
            print("\n[renjucaffe] stopped by user.", flush=True)
        return

    if args.command == "server":
        from gomocup.judge.launcher import run_server

        rc = run_server(
            tournament=args.tournament,
            port=args.port,
            server_dir=args.server_dir,
            dry_run=args.dry_run,
            web_host=args.web_host,
            web_port=args.web_port,
            no_web=args.no_web,
            live_url=args.live_url,
            live_token=args.live_token,
            season_year=args.season_year,
        )
        if rc:
            sys.exit(rc)
        return

    if args.command == "ui":
        import time
        import webbrowser
        from gomocup.web.app import StudioProcessManager, start_web_dashboard

        studio = StudioProcessManager(
            server_dir=args.server_dir,
            client_script=args.client_script,
        )
        srv = start_web_dashboard(
            host=args.web_host,
            port=args.web_port,
            server_dir=studio.server_dir,
            studio=studio,
        )
        print(f"[UI] GomocupJudge Studio running at {srv.url}", flush=True)
        print("[UI] Press Ctrl+C to stop web UI and any launched processes.", flush=True)
        if not args.no_open:
            try:
                webbrowser.open(srv.url)
            except Exception:
                pass
        try:
            while True:
                time.sleep(0.5)
        except KeyboardInterrupt:
            print("\n[UI] Shutting down...", flush=True)
        finally:
            srv.stop()
        return

    if args.command == "clients":
        from gomocup.judge.launcher import parse_core_list, run_clients

        cores = parse_core_list(args.cores) if args.cores else None
        rc = run_clients(
            host=args.host,
            port=args.port,
            count=args.count,
            base_dir=args.base_dir,
            client_script=args.client_script,
            cores=cores,
            cores_per_client=args.cores_per_client,
            affinity_mode=args.affinity,
            allow_oversubscribe=args.allow_oversubscribe,
            rule=args.rule,
            blacklist=args.blacklist,
            debug=args.debug,
            stagger_sec=args.stagger,
            dry_run=args.dry_run,
        )
        if rc:
            sys.exit(rc)
        return

    parser.print_help()
