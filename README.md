# aur-auto-maintainer

Automated daily maintenance for `YoungCrescent`'s AUR packages using GitHub Actions (runs completely in the cloud, even when your computer is offline, with outbound SSH port `22` access to `aur.archlinux.org`).

## Maintained Packages

| Package | Upstream Source | Check Strategy |
| --- | --- | --- |
| `dsh-tauri-desktop-appimage` | https://github.com/dsh-tauri/deepseek-harness-desktop | Latest stable `vX.Y.Z` release with `amd64.AppImage` asset |
| `simpleems` | https://pypi.org/project/simpleEMS/ | Latest PyPI `sdist` + matching `uv.lock` commit on `MohamoudAli12/simpleEMS` |
| `opalx` | https://github.com/OPALX-project/OPAL | Highest numeric `OPAL-X.Y.Z` release with `.tar.xz` asset (avoids GitHub `/releases/latest` pitfall) |

## Schedule & Verification Gate

- **Schedule**: Twice daily at **09:23 and 21:23 Asia/Tokyo** (`00:23` and `12:23 UTC`, `cron: '23 0,12 * * *'`, off-peak minutes to avoid GitHub Actions' congested `00:00 UTC` slot).
- **Build Gate**: Every updated `PKGBUILD` is build-tested inside an ephemeral `archlinux:base-devel` Docker container (`makepkg -s --noconfirm` + `makepkg --printsrcinfo` + informational `namcap`).
- **Safe Push**: Only pushed to `ssh://aur@aur.archlinux.org/<pkg>.git` (`master`) when the build succeeds, `.SRCINFO` matches `PKGBUILD`, and the working tree contains no stray build artifacts.
- **Failure Reporting**: If an update or build fails (for example, a broken patch or missing `uv.lock`), nothing is pushed and a deduplicated GitHub Issue (`[AUR Auto-Maintain] Failed to update <pkg> to <ver>`) is opened automatically.

## Setup: `AUR_SSH_PRIVATE_KEY` Secret

1. Add an SSH **public** key to your AUR profile at https://aur.archlinux.org/account/YoungCrescent/edit (newline-separated if keeping existing keys).
2. Store the matching **private** key as a repository secret named **`AUR_SSH_PRIVATE_KEY`** in **Settings → Secrets and variables → Actions → New repository secret**.
3. Rotate anytime by adding the new public key on AUR, updating the `AUR_SSH_PRIVATE_KEY` secret, and removing the old public key from AUR.

## Manual Run (`workflow_dispatch`)

Open the **Actions** tab → **Maintain AUR Packages** → **Run workflow**:
- `package`: `all`, `dsh-tauri-desktop-appimage`, `simpleems`, or `opalx`
- `dry_run`: Check to run the full Arch Linux Docker build test without pushing to AUR or opening failure issues.
