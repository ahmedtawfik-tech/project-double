"""PROJECT DOUBLE - entry point.

    python main.py serve      # local dashboard (DEMO, simulated)
    python main.py demo       # run the whole replay in the console
    python main.py snapshot   # write publish/snapshot.json once
    python main.py test       # run the test suite

Python 3.9+. No third-party packages. No broker connection anywhere.
"""
from __future__ import annotations

import argparse
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)

from double.config import Config  # noqa: E402
from double.data import DataError, dataset_summary, load_csv_file  # noqa: E402
from double.desk import Desk  # noqa: E402

DEFAULT_CSV = os.path.join(ROOT, "data", "sample_candles.csv")
DEFAULT_SNAPSHOT = os.path.join(ROOT, "docs", "snapshot.json")


def _load(args):
    path = args.csv or DEFAULT_CSV
    try:
        dataset = load_csv_file(path)
    except DataError as exc:
        print("تعذر تحميل البيانات / could not load data:")
        for problem in exc.problems:
            print("  - " + problem)
        raise SystemExit(2)
    return dataset, Config()


def cmd_serve(args) -> None:
    from double.server import serve

    dataset, config = _load(args)
    desk = Desk(dataset, config)
    desk.engine.running = not args.paused
    serve(desk, host=args.host, port=args.port, tick=args.tick,
          snapshot_path=DEFAULT_SNAPSHOT if args.publish else None,
          publish_every=args.publish_every)


def cmd_demo(args) -> None:
    dataset, config = _load(args)
    desk = Desk(dataset, config)
    print("البيانات / data:", dataset_summary(dataset))
    guard = 0
    while not desk.engine.finished and guard < len(dataset.timeline) + 10:
        desk.step(1)
        guard += 1
    snap = desk.snapshot()
    stats = snap["stats"]
    print("\n=== نتيجة المحاكاة (DEMO · SIMULATED) ===")
    print("الرصيد النهائي / final equity : %.2f" % stats["equity"])
    print("صافي النتيجة / net P&L       : %.2f (%.2f%%)" % (stats["net_pnl"], stats["net_pnl_pct"]))
    print("الصفقات / trades             : %d (wins %d, losses %d, win rate %.1f%%)"
          % (stats["trades"], stats["wins"], stats["losses"], stats["win_rate"]))
    print("معامل الربح / profit factor  : %s" % stats["profit_factor"])
    print("التكاليف / fees paid         : %.2f" % stats["fees_paid"])
    print("أقصى تراجع / max drawdown    : %.2f (%.2f%%)"
          % (stats["max_drawdown"], stats["max_drawdown_pct"]))
    print("إعدادات مرفوضة / rejections  : %d" % stats["rejections"])
    print("\nملاحظات التعلّم:")
    for line in snap["learn"].get("observations", []):
        print("  - " + line)
    for line in snap["learn"].get("hypotheses", []):
        print("  ~ " + line)
    if snap["improve"].get("status") == "PROPOSAL":
        print("\nمقترح التطوير (لا يُطبَّق تلقائيًا):", snap["improve"]["title"],
              snap["improve"].get("set"))
        research = snap["research"]
        if research.get("ok"):
            print("  الأساس %.2f مقابل المقترح %.2f على بيانات التحقق -> %s"
                  % (research["baseline"]["net_pnl"], research["candidate"]["net_pnl"],
                     research["verdict"]))
    print("\nهذه نتائج محاكاة تعليمية وليست توقعًا لأي أداء حقيقي.")


def cmd_snapshot(args) -> None:
    dataset, config = _load(args)
    desk = Desk(dataset, config)
    guard = 0
    while not desk.engine.finished and guard < len(dataset.timeline) + 10:
        desk.step(1)
        guard += 1
    path = desk.write_snapshot(args.out or DEFAULT_SNAPSHOT)
    print("snapshot written:", path)


def cmd_live(args) -> None:
    from double.live import run as live_run

    path = args.csv or DEFAULT_CSV
    live_run(path, tick=args.tick, publish_every=args.publish_every,
             snapshot_every=args.snapshot_every, publish=not args.no_publish,
             once=args.once, offset=args.offset, window_bars=args.window_bars)


def cmd_test(args) -> None:
    loader = unittest.TestLoader()
    suite = loader.discover(os.path.join(ROOT, "tests"), pattern="test_*.py")
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    print("\nran=%d failures=%d errors=%d skipped=%d"
          % (result.testsRun, len(result.failures), len(result.errors), len(result.skipped)))
    raise SystemExit(0 if result.wasSuccessful() else 1)


def main() -> None:
    parser = argparse.ArgumentParser(description="PROJECT DOUBLE - simulated six-agent desk")
    sub = parser.add_subparsers(dest="command")

    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--csv", help="path to a candle CSV (default: data/sample_candles.csv)")

    p_serve = sub.add_parser("serve", parents=[common], help="run the local dashboard")
    p_serve.add_argument("--host", default="127.0.0.1")
    p_serve.add_argument("--port", type=int, default=8000)
    p_serve.add_argument("--tick", type=float, default=0.05)
    p_serve.add_argument("--publish", action="store_true", help="also write docs/snapshot.json")
    p_serve.add_argument("--publish-every", type=float, default=60.0)
    p_serve.add_argument("--paused", action="store_true")
    p_serve.set_defaults(func=cmd_serve)

    p_demo = sub.add_parser("demo", parents=[common], help="run the replay in the console")
    p_demo.set_defaults(func=cmd_demo)

    p_snap = sub.add_parser("snapshot", parents=[common], help="write snapshot.json once")
    p_snap.add_argument("--out")
    p_snap.set_defaults(func=cmd_snapshot)

    p_live = sub.add_parser("live", parents=[common], help="keep the published snapshot fresh")
    p_live.add_argument("--tick", type=float, default=0.25)
    p_live.add_argument("--snapshot-every", type=float, default=60.0)
    p_live.add_argument("--publish-every", type=float, default=600.0)
    p_live.add_argument("--no-publish", action="store_true")
    p_live.add_argument("--window-bars", type=int, default=0,
                        help="replay only this many bars (0 = the whole file)")
    p_live.add_argument("--offset", default="0",
                        help="first bar of the window, or 'auto' to pick a new one per run")
    p_live.add_argument("--once", action="store_true")
    p_live.set_defaults(func=cmd_live)

    p_test = sub.add_parser("test", help="run the tests")
    p_test.set_defaults(func=cmd_test)

    args = parser.parse_args()
    if not getattr(args, "command", None):
        parser.print_help()
        return
    args.func(args)


if __name__ == "__main__":
    main()
