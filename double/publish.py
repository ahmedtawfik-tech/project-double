"""Publish the static dashboard to GitHub Pages (standard library only).

The token is read from a file outside the project (default
~/.config/project-double/github_token) and never from source or a chat message.
Only files inside the docs directory are uploaded.
"""
from __future__ import annotations

import base64
import json
import os
import sys
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional

API = "https://api.github.com"
DEFAULT_TOKEN_FILE = os.path.expanduser("~/.config/project-double/github_token")


def _request(method: str, url: str, token: str, payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Authorization", "Bearer " + token)
    req.add_header("Accept", "application/vnd.github+json")
    req.add_header("X-GitHub-Api-Version", "2022-11-28")
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            body = resp.read().decode("utf-8")
            return json.loads(body) if body.strip() else {}
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:300]
        raise RuntimeError("GitHub %s %s -> %s %s" % (method, url, exc.code, detail))


def push_file(repo: str, path: str, data: bytes, token: str, message: str) -> str:
    url = "%s/repos/%s/contents/%s" % (API, repo, path)
    sha = None
    try:
        existing = _request("GET", url, token)
        sha = existing.get("sha")
    except RuntimeError as exc:
        if "404" not in str(exc):
            raise
    payload: Dict[str, Any] = {
        "message": message,
        "content": base64.b64encode(data).decode("ascii"),
        "branch": "main",
    }
    if sha:
        payload["sha"] = sha
    result = _request("PUT", url, token, payload)
    return (result.get("content") or {}).get("sha", "")


def enable_pages(repo: str, token: str) -> str:
    url = "%s/repos/%s/pages" % (API, repo)
    payload = {"source": {"branch": "main", "path": "/"}}
    try:
        info = _request("GET", url, token)
        if info.get("source", {}).get("branch") == "main":
            return info.get("html_url", "")
    except RuntimeError:
        pass
    try:
        info = _request("POST", url, token, payload)
    except RuntimeError:
        info = _request("PUT", url, token, payload)
    return info.get("html_url", "")


def publish_dir(directory: str, repo: str, token: str, message: str,
                extra: Optional[Dict[str, bytes]] = None,
                only: Optional[List[str]] = None) -> Dict[str, Any]:
    pushed = []
    for name in sorted(os.listdir(directory)):
        full = os.path.join(directory, name)
        if not os.path.isfile(full):
            continue
        if only is not None and name not in only:
            continue
        with open(full, "rb") as fh:
            data = fh.read()
        push_file(repo, name, data, token, message + " (" + name + ")")
        pushed.append(name)
    for name, data in (extra or {}).items():
        if only is not None and name not in only:
            continue
        push_file(repo, name, data, token, message + " (" + name + ")")
        pushed.append(name)
    return {"pushed": pushed}


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(description="publish the dashboard to GitHub Pages")
    parser.add_argument("--dir", default="docs")
    parser.add_argument("--repo", default=os.environ.get("PROJECT_DOUBLE_REPO",
                                                        "ahmedtawfik-tech/project-double"))
    parser.add_argument("--token-file", default=DEFAULT_TOKEN_FILE)
    parser.add_argument("--message", default="Update snapshot")
    parser.add_argument("--pages", action="store_true", help="also ensure GitHub Pages is on")
    args = parser.parse_args()

    if not os.path.exists(args.token_file):
        print("no token file at %s" % args.token_file)
        raise SystemExit(2)
    with open(args.token_file, "r", encoding="utf-8") as fh:
        token = fh.read().strip()
    extra = {}
    readme = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "README.md")
    if os.path.exists(readme):
        with open(readme, "rb") as fh:
            extra["README.md"] = fh.read()
    result = publish_dir(args.dir, args.repo, token, args.message, extra)
    print("pushed:", ", ".join(result["pushed"]))
    if args.pages:
        print("pages:", enable_pages(args.repo, token))


if __name__ == "__main__":
    main()
