#!/usr/bin/env bash
set -euo pipefail

IMAGE="aur-builder:latest"
SRCINFO_ONLY=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --image)
      IMAGE="${2:?--image requires a tag}"
      shift 2
      ;;
    --srcinfo-only)
      SRCINFO_ONLY=1
      shift
      ;;
    -*)
      echo "Unknown option: $1" >&2
      exit 1
      ;;
    *)
      break
      ;;
  esac
done

if [[ $# -ne 1 ]]; then
  echo "Usage: $0 [--image <tag>] [--srcinfo-only] <repo_path>" >&2
  exit 1
fi

REPO_PATH="$(realpath "$1")"
if [[ ! -d "${REPO_PATH}" || ! -f "${REPO_PATH}/PKGBUILD" ]]; then
  echo "ERROR: Repo or PKGBUILD not found at ${REPO_PATH}" >&2
  exit 1
fi

OUT_DIR="$(mktemp -d)"
cleanup() {
  rm -rf "${OUT_DIR}"
}
trap cleanup EXIT
chmod 0777 "${OUT_DIR}"

echo "=== Running Arch Linux container check for ${REPO_PATH} (srcinfo_only=${SRCINFO_ONLY}) ==="
docker run --rm \
  -e "SRCINFO_ONLY=${SRCINFO_ONLY}" \
  -v "${REPO_PATH}:/repo:ro" \
  -v "${OUT_DIR}:/out:rw" \
  "${IMAGE}" \
  bash -euo pipefail -c '
    rm -rf /tmp/build/* /tmp/build/.[!.]* /tmp/build/..?* 2>/dev/null || true
    cp -r --no-preserve=ownership /repo/. /tmp/build/
    rm -rf /tmp/build/.git
    cd /tmp/build

    echo "--- Generating .SRCINFO ---"
    makepkg --printsrcinfo > /out/.SRCINFO

    if [[ "${SRCINFO_ONLY}" == "1" ]]; then
      echo "--- --srcinfo-only complete ---"
      exit 0
    fi

    echo "--- Syncing Arch rolling-release package database ---"
    sudo pacman -Sy --noconfirm archlinux-keyring
    sudo pacman -Su --noconfirm

    echo "--- Running makepkg -s --noconfirm ---"
    makepkg -s --noconfirm

    echo "--- Built package(s) ---"
    shopt -s nullglob
    pkgs=(*.pkg.tar.zst)
    if [[ ${#pkgs[@]} -eq 0 ]]; then
      echo "ERROR: No *.pkg.tar.zst package produced!" >&2
      exit 1
    fi
    ls -lh "${pkgs[@]}"

    echo "--- Running namcap (informational) ---"
    namcap PKGBUILD "${pkgs[@]}" || true
  '

if [[ ! -s "${OUT_DIR}/.SRCINFO" ]]; then
  echo "ERROR: Generated .SRCINFO is missing or empty" >&2
  exit 1
fi

cat "${OUT_DIR}/.SRCINFO" > "${REPO_PATH}/.SRCINFO"
chmod 0644 "${REPO_PATH}/.SRCINFO"
echo "=== Updated ${REPO_PATH}/.SRCINFO ==="
