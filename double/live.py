"""Keep the published dashboard fresh.

Runs the replay in a paced loop, writes docs/snapshot.json, and pushes it to
GitHub Pages on an interval. When a session finishes the desk resets and starts
a new simulated session, so the page always shows a live (if slow) simulation.

If this process stops, the page keeps serving the last snapshot: the timestamp
on the page tells the reader how old it is, and it never claims to be live.
"""
from __future__ import annotations

import json
import os
import time
from datetime import datetime
from typing import Optional

from .config import Config
from .data import load_csv_file, slice_by_index
from .desk import Desk

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SNAPSHOT = os.path.join(ROOT, "docs", "snapshot.json")
STATE = os.path.join(ROOT, "state", "live_state.json")


def _stamp(msg: str) -> None:
    print("[%s] %s" % (datetime.now().strftime("%H:%M:%S"), msg), flush=True)


def auto_offset(total_bars: int, window_bars: int, slot_minutes: int = 15) -> int:
    """Pick a different starting point for each scheduled slot.

    Deterministic for a given slot, spread across the file (prime stride), so
    every run replays a different slice while staying reproducible.
    """
    max_start = max(1, total_bars - window_bars)
    slot = int(time.time() // (slot_minutes * 60))
    return (slot * 137) % max_start


def run(csv_path: str, tick: float = 0.25, publish_every: float = 600.0,
        snapshot_every: float = 60.0, publish: bool = True, once: bool = False,
        offset: str = "0", window_bars: int = 0) -> None:
    from . import publish as publisher

    token = ""
    token_file = os.path.expanduser("~/.config/project-double/github_token")
    if publish and os.path.exists(token_file):
        with open(token_file, encoding="utf-8") as fh:
            token = fh.read().strip()
    if publish and not token:
        _stamp("no GitHub token found; snapshots will be written but not published")
        publish = False

    repo = os.environ.get("PROJECT_DOUBLE_REPO", "ahmedtawfik-tech/project-double")
    dataset = load_csv_file(csv_path)
    if window_bars and len(dataset.timeline) > window_bars:
        if str(offset).lower() == "auto":
            start = auto_offset(len(dataset.timeline), window_bars)
        else:
            start = int(offset or 0)
        dataset = slice_by_index(dataset, start, window_bars)
    desk = Desk(dataset, Config())
    desk.engine.running = True
    last_snapshot = 0.0
    last_publish = 0.0
    session = 1
    _stamp("session %d started on %s: %d bars from %s to %s (offset %d of %d)"
           % (session, os.path.basename(csv_path), len(dataset.timeline),
              dataset.timeline[0][0], dataset.timeline[-1][0],
              dataset.source_offset, dataset.source_total_bars or len(dataset.timeline)))

    while True:
        if not desk.engine.finished:
            desk.step(1)
        now = time.time()
        if now - last_snapshot >= snapshot_every:
            last_snapshot = now
            try:
                desk.write_snapshot(SNAPSHOT)
                progress = desk.engine.cursor / max(1, len(dataset.timeline))
                if now - last_publish >= publish_every and publish and progress >= 0.2:
                    last_publish = now
                    first = last_publish == 0.0
                    publisher.publish_dir(
                        os.path.join(ROOT, "docs"), repo, token,
                        "Snapshot %s" % datetime.now().strftime("%Y-%m-%d %H:%M"),
                        only=None if first else ["snapshot.json"])
                    _stamp("published snapshot (progress %.1f%%)" % (
                        desk.engine.cursor / max(1, len(dataset.timeline)) * 100))
                else:
                    _stamp("wrote local snapshot (progress %.1f%%)" % (
                        desk.engine.cursor / max(1, len(dataset.timeline)) * 100))
            except Exception as exc:
                _stamp("publish failed: %s" % exc)
            os.makedirs(os.path.dirname(STATE), exist_ok=True)
            with open(STATE, "w", encoding="utf-8") as fh:
                json.dump({"session": session, "cursor": desk.engine.cursor,
                           "finished": desk.engine.finished,
                           "at": datetime.now().isoformat(timespec="seconds")}, fh)
        if desk.engine.finished:
            try:
                desk.write_snapshot(SNAPSHOT)
                if publish:
                    publisher.publish_dir(os.path.join(ROOT, "docs"), repo, token,
                                          "Session %d complete" % session, only=["snapshot.json"])
                    _stamp("published final snapshot of session %d" % session)
            except Exception as exc:
                _stamp("final publish failed: %s" % exc)
            _stamp("session %d finished: net %.2f on %d trades; restarting in 60s"
                   % (session, desk.engine.stats()["net_pnl"], len(desk.engine.trades)))
            if once:
                return
            time.sleep(60)
            session += 1
            desk.reset()
            desk.engine.running = True
            _stamp("session %d started" % session)
        time.sleep(tick)
