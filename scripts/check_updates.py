#!/usr/bin/env python3
"""Check upstream releases for YoungCrescent's AUR packages."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

USER_AGENT = "aur-maintainer-YoungCrescent"
PACKAGES = ["dsh-tauri-desktop-appimage", "simpleems", "opalx"]


def fetch_json(url: str, timeout: int = 20) -> Any:
    headers = {
        "User-Agent": USER_AGENT,
        "Accept": "application/json",
    }
    if urllib.parse.urlparse(url).hostname == "api.github.com":
        token = os.environ.get("GITHUB_TOKEN", "").strip()
        if token:
            headers["Authorization"] = f"Bearer {token}"

    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def parse_version(version: str) -> tuple[int, ...]:
    cleaned = version.strip()
    if cleaned.startswith("OPAL-"):
        cleaned = cleaned[len("OPAL-") :]
    elif cleaned.startswith("v"):
        cleaned = cleaned[1:]
    if not re.fullmatch(r"\d+(?:\.\d+)*", cleaned):
        raise ValueError(f"Non-numeric version string: {version!r}")
    return tuple(int(part) for part in cleaned.split("."))


def split_aur_version(full_version: str) -> str:
    if "-" in full_version:
        return full_version.rsplit("-", 1)[0]
    return full_version


def fetch_aur_info() -> dict[str, dict[str, Any]]:
    query = "&".join(f"arg[]={pkg}" for pkg in PACKAGES)
    data = fetch_json(f"https://aur.archlinux.org/rpc/v5/info?{query}")
    results = {}
    for entry in data.get("results", []):
        pkg_name = entry["Name"]
        aur_version = entry["Version"]
        results[pkg_name] = {
            "aur_version": aur_version,
            "aur_pkgver": split_aur_version(aur_version),
            "out_of_date": entry.get("OutOfDate"),
            "last_modified": entry.get("LastModified"),
        }
    missing = [pkg for pkg in PACKAGES if pkg not in results]
    if missing:
        raise RuntimeError(f"Missing AUR packages in RPC response: {', '.join(missing)}")
    return results


def check_dsh_tauri(aur: dict[str, Any]) -> dict[str, Any]:
    releases = fetch_json(
        "https://api.github.com/repos/dsh-tauri/deepseek-harness-desktop/releases?per_page=20"
    )
    candidates: list[tuple[tuple[int, ...], dict[str, Any]]] = []
    pattern = re.compile(r"^v(\d+\.\d+\.\d+)$")
    for rel in releases:
        if rel.get("draft") or rel.get("prerelease"):
            continue
        tag = rel.get("tag_name", "")
        match = pattern.match(tag)
        if not match:
            continue
        ver = match.group(1)
        expected_asset = f"Deepseek.Harness.Desktop_{ver}_amd64.AppImage"
        asset = next(
            (a for a in rel.get("assets", []) if a.get("name") == expected_asset),
            None,
        )
        if asset is None:
            continue
        candidates.append(
            (
                parse_version(ver),
                {
                    "tag": tag,
                    "upstream_version": ver,
                    "published_at": rel.get("published_at"),
                    "asset_url": asset.get("browser_download_url"),
                    "asset_digest": asset.get("digest"),
                    "release_url": rel.get("html_url"),
                },
            )
        )
    if not candidates:
        raise RuntimeError(
            "No stable vX.Y.Z release with amd64 AppImage found for dsh-tauri-desktop-appimage"
        )
    best_tuple, best = max(candidates, key=lambda item: item[0])
    return {
        "package": "dsh-tauri-desktop-appimage",
        "source": "https://github.com/dsh-tauri/deepseek-harness-desktop",
        **aur,
        **best,
        "update_available": best_tuple > parse_version(aur["aur_pkgver"]),
    }


def check_simpleems(aur: dict[str, Any]) -> dict[str, Any]:
    pypi = fetch_json("https://pypi.org/pypi/simpleEMS/json")
    info = pypi.get("info", {})
    ver = info.get("version")
    if not ver:
        raise RuntimeError("PyPI response for simpleEMS did not contain info.version")
    sdist = next(
        (u for u in pypi.get("urls", []) if u.get("packagetype") == "sdist"),
        None,
    )
    if sdist is None:
        raise RuntimeError(f"No sdist found on PyPI for simpleEMS {ver}")

    tags = fetch_json("https://api.github.com/repos/MohamoudAli12/simpleEMS/tags?per_page=10")
    expected_tag = f"v{ver}"
    matching_tag = next((t for t in tags if t.get("name") == expected_tag), None)

    return {
        "package": "simpleems",
        "source": "https://pypi.org/project/simpleEMS/",
        **aur,
        "tag": expected_tag if matching_tag else None,
        "tag_exists": matching_tag is not None,
        "tag_commit_sha": matching_tag.get("commit", {}).get("sha") if matching_tag else None,
        "upstream_version": ver,
        "published_at": sdist.get("upload_time_iso_8601"),
        "sdist_filename": sdist.get("filename"),
        "sdist_url": sdist.get("url"),
        "sdist_sha256": sdist.get("digests", {}).get("sha256"),
        "release_url": f"https://pypi.org/project/simpleEMS/{ver}/",
        "update_available": parse_version(ver) > parse_version(aur["aur_pkgver"]),
    }


def check_opalx(aur: dict[str, Any]) -> dict[str, Any]:
    # Do NOT use /releases/latest: upstream published OPAL-2021.1.0 after OPAL-2024.1.0.
    releases = fetch_json(
        "https://api.github.com/repos/OPALX-project/OPAL/releases?per_page=20"
    )
    candidates: list[tuple[tuple[int, ...], dict[str, Any]]] = []
    pattern = re.compile(r"^OPAL-(\d+\.\d+\.\d+)$")
    for rel in releases:
        if rel.get("draft") or rel.get("prerelease"):
            continue
        tag = rel.get("tag_name", "")
        match = pattern.match(tag)
        if not match:
            continue
        ver = match.group(1)
        expected_asset = f"OPAL-{ver}.tar.xz"
        asset = next(
            (a for a in rel.get("assets", []) if a.get("name") == expected_asset),
            None,
        )
        if asset is None:
            continue
        candidates.append(
            (
                parse_version(ver),
                {
                    "tag": tag,
                    "upstream_version": ver,
                    "published_at": rel.get("published_at"),
                    "asset_url": asset.get("browser_download_url"),
                    "asset_digest": asset.get("digest"),
                    "release_url": rel.get("html_url"),
                },
            )
        )
    if not candidates:
        raise RuntimeError(
            "No stable OPAL-X.Y.Z release with OPAL-X.Y.Z.tar.xz asset found for opalx"
        )
    best_tuple, best = max(candidates, key=lambda item: item[0])
    return {
        "package": "opalx",
        "source": "https://github.com/OPALX-project/OPAL",
        **aur,
        **best,
        "update_available": best_tuple > parse_version(aur["aur_pkgver"]),
    }


def check_all_packages() -> list[dict[str, Any]]:
    aur_map = fetch_aur_info()
    return [
        check_dsh_tauri(aur_map["dsh-tauri-desktop-appimage"]),
        check_simpleems(aur_map["simpleems"]),
        check_opalx(aur_map["opalx"]),
    ]


def print_table(rows: list[dict[str, Any]]) -> None:
    headers = ("Package", "AUR Version", "Upstream", "Update?", "Notes")
    widths = [len(h) for h in headers]
    table_rows: list[tuple[str, str, str, str, str]] = []
    for r in rows:
        notes_parts = []
        if r.get("out_of_date"):
            notes_parts.append("flagged out-of-date")
        if r["package"] == "simpleems" and not r.get("tag_exists"):
            notes_parts.append(f"no v{r['upstream_version']} git tag")
        if r.get("tag"):
            notes_parts.append(f"tag={r['tag']}")
        row = (
            r["package"],
            r["aur_version"],
            r["upstream_version"],
            "YES" if r["update_available"] else "no",
            "; ".join(notes_parts),
        )
        table_rows.append(row)
        for i, val in enumerate(row):
            widths[i] = max(widths[i], len(val))

    fmt = "  ".join(f"{{:<{w}}}" for w in widths)
    print(fmt.format(*headers))
    print(fmt.format(*("-" * w for w in widths)))
    for row in table_rows:
        print(fmt.format(*row))


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Check upstream updates for YoungCrescent's AUR packages."
    )
    parser.add_argument(
        "--json", action="store_true", help="Output structured JSON instead of a table."
    )
    args = parser.parse_args()

    try:
        results = check_all_packages()
    except (urllib.error.URLError, urllib.error.HTTPError, RuntimeError, ValueError, KeyError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(results, indent=2))
    else:
        print_table(results)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
