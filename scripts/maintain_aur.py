#!/usr/bin/env python3
"""Orchestrate automated AUR package checks, Arch Docker builds, pushes, and failure issues."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
CHECK_SCRIPT = SCRIPTS_DIR / "check_updates.py"
UPDATE_SCRIPT = SCRIPTS_DIR / "update_pkgbuild.py"
BUILD_SCRIPT = SCRIPTS_DIR / "build_test_arch.sh"
DOCKER_IMAGE = "aur-builder:latest"

MAINTAINER_NAME = "YoungCrescent"
MAINTAINER_EMAIL = "jy792505@mail.ustc.edu.cn"


def run_cmd(
    cmd: list[str],
    *,
    cwd: Path | None = None,
    check: bool = True,
) -> subprocess.CompletedProcess[str]:
    print(f"+ {' '.join(cmd)}", flush=True)
    proc = subprocess.run(
        cmd,
        cwd=str(cwd) if cwd else None,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    if proc.stdout:
        print(proc.stdout, end="", flush=True)
    if check and proc.returncode != 0:
        raise RuntimeError(
            f"Command failed (exit {proc.returncode}): {' '.join(cmd)}\n"
            + "\n".join(proc.stdout.splitlines()[-60:])
        )
    return proc


def github_api(method: str, path: str, payload: dict[str, Any] | None = None) -> Any:
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    repo = os.environ.get("GITHUB_REPOSITORY", "").strip()
    if not token or not repo:
        return None
    url = f"https://api.github.com/repos/{repo}/{path.lstrip('/')}"
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {
        "User-Agent": "aur-maintainer-YoungCrescent",
        "Accept": "application/vnd.github+json",
        "Authorization": f"Bearer {token}",
    }
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=30) as resp:
        raw = resp.read().decode("utf-8")
        return json.loads(raw) if raw else None


def open_failure_issue(pkg: str, version: str, error_text: str) -> str | None:
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    repo = os.environ.get("GITHUB_REPOSITORY", "").strip()
    if not token or not repo:
        return None

    title = f"[AUR Auto-Maintain] Failed to update {pkg} to {version}"
    try:
        open_issues = github_api("GET", "issues?state=open&per_page=100") or []
        for issue in open_issues:
            if issue.get("title") == title and "pull_request" not in issue:
                return issue.get("html_url")

        tail_lines = "\n".join(error_text.splitlines()[-60:])
        run_url = ""
        server_url = os.environ.get("GITHUB_SERVER_URL", "https://github.com")
        run_id = os.environ.get("GITHUB_RUN_ID", "")
        if run_id:
            run_url = f"\n\nWorkflow run: {server_url}/{repo}/actions/runs/{run_id}"

        body = (
            f"Automated update of AUR package **`{pkg}`** to **`{version}`** failed "
            f"and was **not pushed** to AUR.\n\n"
            f"### Error Summary\n\n```\n{tail_lines}\n```{run_url}\n"
        )
        created = github_api("POST", "issues", {"title": title, "body": body})
        return created.get("html_url") if isinstance(created, dict) else None
    except Exception as exc:
        print(f"WARNING: Could not open GitHub issue for {pkg}: {exc}", file=sys.stderr)
        return None


def write_summary(rows: list[dict[str, str]]) -> None:
    lines = [
        "## AUR Auto-Maintenance Summary",
        "",
        "| Package | AUR Version | Upstream | Status | Notes |",
        "| --- | --- | --- | --- | --- |",
    ]
    for r in rows:
        lines.append(
            f"| `{r['package']}` | `{r['aur_version']}` | `{r['upstream_version']}` "
            f"| {r['status']} | {r['notes']} |"
        )
    summary_md = "\n".join(lines) + "\n"
    print("\n" + summary_md, flush=True)

    summary_path = os.environ.get("GITHUB_STEP_SUMMARY", "").strip()
    if summary_path:
        with open(summary_path, "a", encoding="utf-8") as fh:
            fh.write(summary_md)


def verify_srcinfo(srcinfo_path: Path, expected_ver: str, expected_rel: str = "1") -> None:
    text = srcinfo_path.read_text(encoding="utf-8")
    if not re.search(rf"^\s*pkgver\s*=\s*{re.escape(expected_ver)}\s*$", text, re.M):
        raise RuntimeError(f".SRCINFO does not contain pkgver = {expected_ver}")
    if not re.search(rf"^\s*pkgrel\s*=\s*{re.escape(expected_rel)}\s*$", text, re.M):
        raise RuntimeError(f".SRCINFO does not contain pkgrel = {expected_rel}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Maintain YoungCrescent's AUR packages.")
    parser.add_argument(
        "--package",
        default="all",
        choices=["all", "dsh-tauri-desktop-appimage", "simpleems", "opalx"],
        help="Target package (default: all).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Run build verification without pushing to AUR or opening issues.",
    )
    args = parser.parse_args()

    check_proc = subprocess.run(
        [sys.executable, str(CHECK_SCRIPT), "--json"],
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    if check_proc.returncode != 0:
        print(check_proc.stderr, file=sys.stderr)
        return 1

    entries: list[dict[str, Any]] = json.loads(check_proc.stdout)
    if args.package != "all":
        entries = [e for e in entries if e["package"] == args.package]

    to_update = [e for e in entries if e.get("update_available")]
    summary_rows: list[dict[str, str]] = []

    for e in entries:
        if not e.get("update_available"):
            notes = "Already matches upstream"
            if e["package"] == "simpleems" and not e.get("tag_exists"):
                notes = f"Already matches upstream (no v{e['upstream_version']} tag)"
            summary_rows.append(
                {
                    "package": e["package"],
                    "aur_version": e["aur_version"],
                    "upstream_version": e["upstream_version"],
                    "status": "Up to date",
                    "notes": notes,
                }
            )

    if not to_update:
        write_summary(summary_rows)
        return 0

    if not args.dry_run:
        run_cmd(["ssh", "-T", "-o", "BatchMode=yes", "-o", "ConnectTimeout=15", "aur@aur.archlinux.org", "list-repos"])

    run_cmd(["docker", "build", "-t", DOCKER_IMAGE, str(REPO_ROOT)])

    any_failed = False
    for meta in to_update:
        pkg = meta["package"]
        ver = meta["upstream_version"]
        aur_ver = meta["aur_version"]
        try:
            with tempfile.TemporaryDirectory(prefix=f"aur-{pkg}-") as tmpdir:
                repo_dir = Path(tmpdir) / pkg
                meta_path = Path(tmpdir) / "meta.json"
                meta_path.write_text(json.dumps(meta, indent=2), encoding="utf-8")

                run_cmd(["git", "clone", f"https://aur.archlinux.org/{pkg}.git", str(repo_dir)])
                run_cmd(["git", "config", "user.name", MAINTAINER_NAME], cwd=repo_dir)
                run_cmd(["git", "config", "user.email", MAINTAINER_EMAIL], cwd=repo_dir)
                run_cmd(
                    ["git", "remote", "set-url", "--push", "origin", f"ssh://aur@aur.archlinux.org/{pkg}.git"],
                    cwd=repo_dir,
                )

                upd_proc = subprocess.run(
                    [
                        sys.executable,
                        str(UPDATE_SCRIPT),
                        "--pkg",
                        pkg,
                        "--repo-dir",
                        str(repo_dir),
                        "--metadata-file",
                        str(meta_path),
                    ],
                    text=True,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                )
                if upd_proc.returncode != 0:
                    raise RuntimeError(
                        f"update_pkgbuild.py failed:\n{upd_proc.stderr}\n{upd_proc.stdout}"
                    )
                upd_info = json.loads(upd_proc.stdout.strip().splitlines()[-1])

                run_cmd([str(BUILD_SCRIPT), "--image", DOCKER_IMAGE, str(repo_dir)])
                verify_srcinfo(repo_dir / ".SRCINFO", ver, "1")

                for rem in upd_info.get("remove_files", []):
                    run_cmd(["git", "rm", "-f", "--ignore-unmatch", "--", rem], cwd=repo_dir)
                for stage in upd_info["stage_files"]:
                    run_cmd(["git", "add", "--", stage], cwd=repo_dir)

                porcelain = run_cmd(["git", "status", "--porcelain"], cwd=repo_dir).stdout.splitlines()
                untracked = [line for line in porcelain if line.startswith("??")]
                if untracked:
                    raise RuntimeError(f"Unexpected untracked files left in repo: {untracked}")

                commit_msg = upd_info["commit_message"]
                run_cmd(["git", "commit", "-m", commit_msg], cwd=repo_dir)
                short_sha = run_cmd(["git", "rev-parse", "--short", "HEAD"], cwd=repo_dir).stdout.strip()

                if args.dry_run:
                    summary_rows.append(
                        {
                            "package": pkg,
                            "aur_version": aur_ver,
                            "upstream_version": ver,
                            "status": "Dry-run passed",
                            "notes": f"Build succeeded (`{short_sha}`, not pushed)",
                        }
                    )
                else:
                    run_cmd(["git", "push", "origin", "master"], cwd=repo_dir)
                    summary_rows.append(
                        {
                            "package": pkg,
                            "aur_version": aur_ver,
                            "upstream_version": ver,
                            "status": "Updated & pushed",
                            "notes": f"Commit `{short_sha}` (`{ver}-1`)",
                        }
                    )
        except Exception as exc:
            any_failed = True
            err_msg = str(exc)
            print(f"ERROR processing {pkg}: {err_msg}", file=sys.stderr, flush=True)
            note = "Build/update failed (not pushed)"
            if not args.dry_run:
                issue_url = open_failure_issue(pkg, ver, err_msg)
                if issue_url:
                    note = f"Failed; see issue: {issue_url}"
            summary_rows.append(
                {
                    "package": pkg,
                    "aur_version": aur_ver,
                    "upstream_version": ver,
                    "status": "Failed",
                    "notes": note,
                }
            )

    write_summary(summary_rows)
    return 1 if any_failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
