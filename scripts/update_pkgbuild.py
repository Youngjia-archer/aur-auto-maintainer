#!/usr/bin/env python3
"""Update PKGBUILD files for YoungCrescent's AUR packages while preserving comments."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

USER_AGENT = "aur-maintainer-YoungCrescent"


def make_request(url: str) -> urllib.request.Request:
    headers = {"User-Agent": USER_AGENT}
    if urllib.parse.urlparse(url).hostname == "api.github.com":
        headers["Accept"] = "application/json"
        token = os.environ.get("GITHUB_TOKEN", "").strip()
        if token:
            headers["Authorization"] = f"Bearer {token}"
    return urllib.request.Request(url, headers=headers)


def fetch_json(url: str, timeout: int = 30) -> Any:
    with urllib.request.urlopen(make_request(url), timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def fetch_text(url: str, timeout: int = 30) -> str:
    with urllib.request.urlopen(make_request(url), timeout=timeout) as resp:
        return resp.read().decode("utf-8")


def sha256_url(url: str, timeout: int = 120) -> str:
    digest = hashlib.sha256()
    with urllib.request.urlopen(make_request(url), timeout=timeout) as resp:
        while True:
            chunk = resp.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest().lower()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest().lower()


def digest_or_download_sha256(asset_digest: str | None, asset_url: str) -> str:
    if asset_digest:
        match = re.fullmatch(r"sha256:([0-9a-fA-F]{64})", asset_digest.strip())
        if match:
            return match.group(1).lower()
    return sha256_url(asset_url)


def sub_exact_once(pattern: str, repl: str, content: str, label: str, flags: int = 0) -> str:
    new_content, count = re.subn(pattern, repl, content, flags=flags)
    if count != 1:
        raise RuntimeError(f"Expected exactly 1 match for {label}, got {count}")
    return new_content


def replace_hashes_in_array(content: str, array_name: str, new_hashes: list[str]) -> str:
    pattern = rf"(^{re.escape(array_name)}=\()([^)]*)(\))"
    match = re.search(pattern, content, flags=re.M | re.S)
    if not match:
        raise RuntimeError(f"Could not find {array_name}=(...) in PKGBUILD")

    body = match.group(2)
    existing = list(re.finditer(r"['\"]([0-9a-fA-F]{64}|SKIP)['\"]", body))
    if len(existing) != len(new_hashes):
        raise RuntimeError(
            f"{array_name} has {len(existing)} checksum entries, expected {len(new_hashes)}"
        )

    parts: list[str] = []
    cursor = 0
    for idx, item in enumerate(existing):
        quote = item.group(0)[0]
        parts.append(body[cursor : item.start()])
        parts.append(f"{quote}{new_hashes[idx]}{quote}")
        cursor = item.end()
    parts.append(body[cursor:])
    new_body = "".join(parts)

    return content[: match.start(2)] + new_body + content[match.end(2) :]


def update_dsh_tauri(repo_dir: Path, meta: dict[str, Any]) -> dict[str, Any]:
    ver = meta["upstream_version"]
    pkgbuild_path = repo_dir / "PKGBUILD"
    content = pkgbuild_path.read_text(encoding="utf-8")

    base_raw = f"https://raw.githubusercontent.com/dsh-tauri/deepseek-harness-desktop/v{ver}"
    lic_sha = sha256_url(f"{base_raw}/LICENSE")
    lic_det_sha = sha256_url(f"{base_raw}/LICENSE.details")
    appimage_sha = digest_or_download_sha256(meta.get("asset_digest"), meta["asset_url"])

    content = sub_exact_once(r"^pkgver=.*$", f"pkgver={ver}", content, "pkgver", flags=re.M)
    content = sub_exact_once(r"^pkgrel=.*$", "pkgrel=1", content, "pkgrel", flags=re.M)
    content = replace_hashes_in_array(content, "sha256sums", [lic_sha, lic_det_sha])
    content = replace_hashes_in_array(content, "sha256sums_x86_64", [appimage_sha])

    pkgbuild_path.write_text(content, encoding="utf-8")
    return {
        "commit_message": f"{ver}-1: 更新官方 AppImage 至 {ver}",
        "stage_files": ["PKGBUILD", ".SRCINFO"],
        "remove_files": [],
    }


def resolve_simpleems_uv_lock(ver: str, tag_commit_sha: str | None) -> tuple[str, str]:
    candidates: list[str] = []
    if tag_commit_sha:
        candidates.append(tag_commit_sha)
    commits = fetch_json("https://api.github.com/repos/MohamoudAli12/simpleEMS/commits?per_page=30")
    for c in commits:
        sha = c.get("sha")
        if sha and sha not in candidates:
            candidates.append(sha)

    ver_re = re.compile(rf'^\s*version\s*=\s*"{re.escape(ver)}"\s*$', re.M)
    for sha in candidates:
        raw_base = f"https://raw.githubusercontent.com/MohamoudAli12/simpleEMS/{sha}"
        try:
            pyproject = fetch_text(f"{raw_base}/pyproject.toml")
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                continue
            raise
        if not ver_re.search(pyproject):
            continue
        try:
            uv_lock_sha = sha256_url(f"{raw_base}/uv.lock")
            return sha, uv_lock_sha
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                continue
            raise

    raise RuntimeError(
        f"Could not find commit on MohamoudAli12/simpleEMS with pyproject.toml version={ver} and uv.lock"
    )


def update_simpleems(repo_dir: Path, meta: dict[str, Any]) -> dict[str, Any]:
    ver = meta["upstream_version"]
    pkgbuild_path = repo_dir / "PKGBUILD"
    content = pkgbuild_path.read_text(encoding="utf-8")

    sdist_url: str = meta["sdist_url"]
    sdist_sha: str = meta.get("sdist_sha256") or sha256_url(sdist_url)
    matched_sha, uv_lock_sha = resolve_simpleems_uv_lock(ver, meta.get("tag_commit_sha"))

    expected_suffix = f"/simpleems-{ver}.tar.gz"
    if not sdist_url.endswith(expected_suffix):
        raise RuntimeError(
            f"Unexpected simpleEMS sdist URL format: {sdist_url!r} (expected suffix {expected_suffix!r})"
        )
    templated_sdist_url = sdist_url[: -len(expected_suffix)] + "/simpleems-$pkgver.tar.gz"

    content = sub_exact_once(r"^pkgver=.*$", f"pkgver={ver}", content, "pkgver", flags=re.M)
    content = sub_exact_once(r"^pkgrel=.*$", "pkgrel=1", content, "pkgrel", flags=re.M)
    content = sub_exact_once(
        r"^_commit=.*$", f"_commit={matched_sha}", content, "_commit", flags=re.M
    )
    content = sub_exact_once(
        r"https://files\.pythonhosted\.org/packages/[^\"')\s]+",
        templated_sdist_url,
        content,
        "PyPI sdist URL",
    )
    content = replace_hashes_in_array(content, "sha256sums", [sdist_sha, uv_lock_sha])

    pkgbuild_path.write_text(content, encoding="utf-8")
    return {
        "commit_message": f"simpleems {ver}-1",
        "stage_files": ["PKGBUILD", ".SRCINFO"],
        "remove_files": [],
    }


def update_opalx(repo_dir: Path, meta: dict[str, Any]) -> dict[str, Any]:
    ver = meta["upstream_version"]
    pkgbuild_path = repo_dir / "PKGBUILD"
    content = pkgbuild_path.read_text(encoding="utf-8")

    old_ver_match = re.search(r"^pkgver=(\S+)\s*$", content, flags=re.M)
    if not old_ver_match:
        raise RuntimeError("Could not read current pkgver from opalx PKGBUILD")
    old_ver = old_ver_match.group(1)

    sha_match = re.search(r"^sha256sums=\(([^)]*)\)", content, flags=re.M | re.S)
    if not sha_match:
        raise RuntimeError("Could not read current sha256sums from opalx PKGBUILD")
    current_hashes = re.findall(r"['\"]([0-9a-fA-F]{64}|SKIP)['\"]", sha_match.group(1))
    if len(current_hashes) != 3:
        raise RuntimeError(f"Expected 3 sha256sums in opalx PKGBUILD, found {len(current_hashes)}")
    h5hut_sha = current_hashes[1]

    tar_sha = digest_or_download_sha256(meta.get("asset_digest"), meta["asset_url"])

    old_patch_name = f"opal-{old_ver}-build.patch"
    new_patch_name = f"opal-{ver}-build.patch"
    old_patch_path = repo_dir / old_patch_name
    new_patch_path = repo_dir / new_patch_name

    stage_files = ["PKGBUILD", ".SRCINFO"]
    remove_files: list[str] = []

    if old_patch_path.exists() and old_ver != ver:
        shutil.copy2(old_patch_path, new_patch_path)
        old_patch_path.unlink()
        stage_files.append(new_patch_name)
        remove_files.append(old_patch_name)
        content = sub_exact_once(
            re.escape(old_patch_name),
            new_patch_name,
            content,
            "opal build patch filename",
        )
        patch_sha = sha256_file(new_patch_path)
    elif new_patch_path.exists():
        patch_sha = sha256_file(new_patch_path)
    else:
        raise RuntimeError(f"Expected build patch {old_patch_name} not found in opalx repo")

    content = sub_exact_once(r"^pkgver=.*$", f"pkgver={ver}", content, "pkgver", flags=re.M)
    content = sub_exact_once(r"^pkgrel=.*$", "pkgrel=1", content, "pkgrel", flags=re.M)
    content = replace_hashes_in_array(content, "sha256sums", [tar_sha, h5hut_sha, patch_sha])

    pkgbuild_path.write_text(content, encoding="utf-8")
    return {
        "commit_message": f"opalx {ver}-1: update to {ver}",
        "stage_files": stage_files,
        "remove_files": remove_files,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Update an AUR package PKGBUILD.")
    parser.add_argument("--pkg", required=True, choices=["dsh-tauri-desktop-appimage", "simpleems", "opalx"])
    parser.add_argument("--repo-dir", required=True, help="Path to cloned AUR git repository")
    parser.add_argument("--metadata-file", required=True, help="Path to JSON file with check_updates entry")
    args = parser.parse_args()

    repo_dir = Path(args.repo_dir).resolve()
    meta = json.loads(Path(args.metadata_file).read_text(encoding="utf-8"))

    try:
        if args.pkg == "dsh-tauri-desktop-appimage":
            result = update_dsh_tauri(repo_dir, meta)
        elif args.pkg == "simpleems":
            result = update_simpleems(repo_dir, meta)
        elif args.pkg == "opalx":
            result = update_opalx(repo_dir, meta)
        else:
            raise RuntimeError(f"Unsupported package: {args.pkg}")
    except Exception as exc:
        print(f"ERROR updating {args.pkg}: {exc}", file=sys.stderr)
        return 1

    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
