#!/usr/bin/env python3
"""Root oneshot: download, verify, and install the latest OS-Pariah RPM from GitHub.

Mandatory gates (any failure aborts before install):
  1. Effective UID must be 0 (root).
  2. Both the RPM and its .sha256 sibling must exist on the release and download.
  3. SHA256 of the RPM must match the checksum file.
  4. rpm --checksig must confirm the OS-Pariah ecosystem GPG signature.

Started only via: systemctl start os-pariah-apply-update.service
(Web UI may sudo that one fixed command; it never runs zypper itself.)
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

GITHUB_REPO = "jjtkalt/OS-Pariah-Portal"
GITHUB_API = f"https://api.github.com/repos/{GITHUB_REPO}"
USER_AGENT = "OS-Pariah-Portal-ApplyUpdate/1.0"
STATUS_PATH = Path("/var/lib/os-pariah/update_status.json")
LOCK_PATH = Path("/var/lib/os-pariah/update_apply.lock")
WORK_DIR = Path("/var/tmp/os-pariah-update")
APPLY_UNIT = "os-pariah-apply-update.service"

_TAG_RE = re.compile(r"^v?\d+\.\d+\.\d+")
_RPM_NAME_RE = re.compile(r"^os-pariah-\d+\.\d+\.\d+-\d+\.x86_64\.rpm$")


class UpdateError(Exception):
    """Abort with a Super Admin–visible message."""


@dataclass
class ReleaseAssets:
    tag: str
    html_url: str
    rpm_name: str
    rpm_url: str
    sha_name: str
    sha_url: str


class Host:
    """Real system access. Tests substitute a fake with the same methods."""

    def geteuid(self) -> int:
        return os.geteuid()

    def exists(self, path: str | Path) -> bool:
        return Path(path).exists()

    def mkdir(self, path: str | Path, mode: int = 0o700) -> None:
        Path(path).mkdir(parents=True, exist_ok=True)
        os.chmod(path, mode)

    def write_bytes(self, path: str | Path, data: bytes, mode: int = 0o600) -> None:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(target.name + ".tmp")
        tmp.write_bytes(data)
        os.chmod(tmp, mode)
        tmp.replace(target)

    def write_text(self, path: str | Path, text: str, mode: int = 0o640) -> None:
        self.write_bytes(path, text.encode("utf-8"), mode=mode)

    def read_text(self, path: str | Path) -> str:
        return Path(path).read_text(encoding="utf-8")

    def read_bytes(self, path: str | Path) -> bytes:
        return Path(path).read_bytes()

    def unlink(self, path: str | Path) -> None:
        Path(path).unlink(missing_ok=True)

    def http_get_json(self, url: str) -> dict:
        request = urllib.request.Request(
            url,
            headers={
                "Accept": "application/vnd.github+json",
                "User-Agent": USER_AGENT,
                "X-GitHub-Api-Version": "2022-11-28",
            },
        )
        with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310
            return json.loads(response.read().decode("utf-8"))

    def http_get_bytes(self, url: str) -> bytes:
        if not url.startswith("https://"):
            raise UpdateError("Refusing to download over a non-HTTPS URL.")
        request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(request, timeout=120) as response:  # noqa: S310
            return response.read()

    def run(self, cmd: list[str]) -> tuple[int, str]:
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        return proc.returncode, (proc.stdout + proc.stderr).strip()

    def local_version(self) -> str:
        # Prefer the installed package version when available.
        code, out = self.run(["rpm", "-q", "--qf", "%{VERSION}", "os-pariah"])
        if code == 0 and out.strip():
            return out.strip()
        version_py = Path("/opt/os-pariah/app/version.py")
        if version_py.is_file():
            for line in version_py.read_text(encoding="utf-8").splitlines():
                if line.startswith("__version__"):
                    _, _, raw = line.partition("=")
                    return raw.strip().strip("\"'")
        return "unknown"


def write_status(host: Host, **fields) -> None:
    payload = {
        "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        **fields,
    }
    try:
        host.mkdir(STATUS_PATH.parent, mode=0o750)
        host.write_text(
            STATUS_PATH, json.dumps(payload, indent=2, sort_keys=True) + "\n"
        )
    except OSError as exc:
        print(f"WARNING: could not write status file: {exc}", file=sys.stderr)


def read_status(host: Host | None = None) -> dict:
    host = host or Host()
    try:
        data = json.loads(host.read_text(STATUS_PATH))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def acquire_lock(host: Host) -> None:
    host.mkdir(LOCK_PATH.parent, mode=0o750)
    if host.exists(LOCK_PATH):
        raise UpdateError(
            "Another portal update appears to be in progress "
            f"({LOCK_PATH} exists). Wait for it to finish or remove the lock if it is stale."
        )
    host.write_text(LOCK_PATH, str(os.getpid()) + "\n", mode=0o600)


def release_lock(host: Host) -> None:
    with contextlib.suppress(OSError):
        host.unlink(LOCK_PATH)


def require_root(host: Host) -> None:
    if host.geteuid() != 0:
        raise UpdateError(
            "Portal update must run as root (effective UID 0) via "
            f"`systemctl start {APPLY_UNIT}`. Refusing to continue as a non-root process."
        )


def _normalize_tag(tag: str) -> str:
    tag = (tag or "").strip()
    if tag.lower() == "latest":
        return "latest"
    if not _TAG_RE.match(tag):
        raise UpdateError(
            f"Invalid target version {tag!r}. Use 'latest' or a tag like v1.2.5."
        )
    return tag if tag.startswith("v") else f"v{tag}"


def resolve_release(host: Host, target: str) -> ReleaseAssets:
    target = _normalize_tag(target)
    if target == "latest":
        url = f"{GITHUB_API}/releases/latest"
    else:
        url = f"{GITHUB_API}/releases/tags/{target}"
    try:
        data = host.http_get_json(url)
    except (urllib.error.URLError, TimeoutError, ValueError, OSError) as exc:
        raise UpdateError(f"Could not fetch GitHub release metadata: {exc}") from exc

    tag = str(data.get("tag_name") or "").strip()
    html_url = str(data.get("html_url") or "").strip()
    assets = data.get("assets") or []
    if not tag or not isinstance(assets, list):
        raise UpdateError("GitHub release metadata was incomplete.")

    rpm_asset = None
    sha_asset = None
    for asset in assets:
        if not isinstance(asset, dict):
            continue
        name = str(asset.get("name") or "")
        if _RPM_NAME_RE.match(name):
            rpm_asset = asset
        elif name.endswith(".rpm.sha256") and name.startswith("os-pariah-"):
            sha_asset = asset

    if rpm_asset is None or sha_asset is None:
        raise UpdateError(
            f"Release {tag} must publish both an os-pariah-*.x86_64.rpm and a matching "
            "*.rpm.sha256 asset. One or both are missing; update aborted."
        )

    rpm_url = str(rpm_asset.get("browser_download_url") or "")
    sha_url = str(sha_asset.get("browser_download_url") or "")
    if not rpm_url.startswith("https://") or not sha_url.startswith("https://"):
        raise UpdateError("Release asset download URLs must be HTTPS.")

    sha_name = str(sha_asset.get("name") or "")
    rpm_name = str(rpm_asset.get("name") or "")
    if sha_name != f"{rpm_name}.sha256":
        raise UpdateError(
            f"Checksum asset {sha_name!r} does not match the RPM name {rpm_name!r} "
            f"(expected {rpm_name}.sha256). Update aborted."
        )

    return ReleaseAssets(
        tag=tag,
        html_url=html_url,
        rpm_name=rpm_name,
        rpm_url=rpm_url,
        sha_name=sha_name,
        sha_url=sha_url,
    )


def download_assets(host: Host, assets: ReleaseAssets) -> tuple[Path, Path]:
    host.mkdir(WORK_DIR, mode=0o700)
    rpm_path = WORK_DIR / assets.rpm_name
    sha_path = WORK_DIR / assets.sha_name
    try:
        host.write_bytes(rpm_path, host.http_get_bytes(assets.rpm_url), mode=0o600)
        host.write_bytes(sha_path, host.http_get_bytes(assets.sha_url), mode=0o600)
    except (urllib.error.URLError, TimeoutError, OSError, UpdateError) as exc:
        raise UpdateError(
            f"Failed to download the RPM and/or .sha256 from the release: {exc}"
        ) from exc
    if not host.exists(rpm_path) or not host.exists(sha_path):
        raise UpdateError(
            "Download finished but the RPM and/or .sha256 file is missing on disk."
        )
    return rpm_path, sha_path


def verify_sha256(host: Host, rpm_path: Path, sha_path: Path) -> None:
    try:
        checksum_text = host.read_text(sha_path).strip()
    except OSError as exc:
        raise UpdateError(f"Could not read .sha256 file: {exc}") from exc
    # Formats: "<hex>  <filename>" or "<hex>"
    hex_part = checksum_text.split()[0] if checksum_text else ""
    if not re.fullmatch(r"[0-9a-fA-F]{64}", hex_part):
        raise UpdateError(
            "The .sha256 file is malformed (expected a 64-character hex digest). "
            "Update aborted."
        )
    digest = hashlib.sha256(host.read_bytes(rpm_path)).hexdigest()
    if digest.lower() != hex_part.lower():
        raise UpdateError(
            "SHA256 mismatch between the downloaded RPM and the .sha256 file. "
            "Update aborted; nothing was installed."
        )


def verify_rpm_signature(host: Host, rpm_path: Path) -> None:
    code, out = host.run(["rpm", "--checksig", str(rpm_path)])
    combined = out.lower()
    key_hint = (
        " Import the OS-Pariah ecosystem signing key "
        "(`rpm --import` — see README.md § PGP signing key) and retry."
    )
    if code != 0:
        hint = ""
        if any(
            needle in combined
            for needle in ("not found", "no pubkey", "nokey", "keyid", "public key")
        ):
            hint = key_hint
        raise UpdateError(
            f"RPM signature verification failed (`rpm --checksig`).{hint} "
            f"Detail: {out or f'exit {code}'}"
        )
    # Digests-only OK is not enough: the package must carry a trusted GPG/PGP signature.
    has_sig = "pgp" in combined or "gpg" in combined or "signature" in combined
    if not has_sig or "ok" not in combined:
        raise UpdateError(
            "RPM GPG/PGP signature was missing or not OK."
            f"{key_hint} Detail: {out or '(empty checksig output)'}"
        )


def install_and_restart(host: Host, rpm_path: Path) -> None:
    # Signature already verified; install with rpm so we do not depend on a zypper repo.
    code, out = host.run(["/usr/bin/rpm", "-Uvh", str(rpm_path)])
    if code != 0:
        raise UpdateError(f"rpm -Uvh failed: {out or f'exit {code}'}")

    code, out = host.run(["/bin/systemctl", "restart", "os-pariah.service"])
    if code != 0:
        raise UpdateError(
            f"Package installed but `systemctl restart os-pariah.service` failed: "
            f"{out or f'exit {code}'}. Check journalctl -u os-pariah."
        )


def apply_update(host: Host, target: str = "latest") -> dict:
    local = host.local_version()
    try:
        require_root(host)
    except UpdateError as exc:
        write_status(
            host,
            state="error",
            ok=False,
            local_version=local,
            target=target,
            message=str(exc),
        )
        raise
    acquire_lock(host)
    write_status(
        host,
        state="running",
        ok=False,
        local_version=local,
        target=target,
        message="Update in progress.",
    )
    try:
        assets = resolve_release(host, target)
        write_status(
            host,
            state="running",
            ok=False,
            local_version=local,
            target=assets.tag,
            release_url=assets.html_url,
            message=f"Downloading {assets.rpm_name} and checksum…",
        )
        rpm_path, sha_path = download_assets(host, assets)
        write_status(
            host,
            state="running",
            ok=False,
            local_version=local,
            target=assets.tag,
            release_url=assets.html_url,
            message="Verifying SHA256…",
        )
        verify_sha256(host, rpm_path, sha_path)
        write_status(
            host,
            state="running",
            ok=False,
            local_version=local,
            target=assets.tag,
            release_url=assets.html_url,
            message="Verifying RPM signature…",
        )
        verify_rpm_signature(host, rpm_path)
        write_status(
            host,
            state="running",
            ok=False,
            local_version=local,
            target=assets.tag,
            release_url=assets.html_url,
            message="Installing RPM and restarting os-pariah…",
        )
        install_and_restart(host, rpm_path)
        result = {
            "state": "ok",
            "ok": True,
            "local_version": local,
            "target": assets.tag,
            "release_url": assets.html_url,
            "message": (
                f"Updated from {local} to {assets.tag}. "
                "Migrations run automatically on service start."
            ),
        }
        write_status(host, **result)
        return result
    except UpdateError as exc:
        write_status(
            host,
            state="error",
            ok=False,
            local_version=local,
            target=target,
            message=str(exc),
        )
        raise
    finally:
        release_lock(host)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Apply a verified OS-Pariah RPM update.")
    p.add_argument(
        "--target",
        default="latest",
        help="Release tag (e.g. v1.2.5) or 'latest' (default).",
    )
    return p


def main(argv=None, *, host: Host | None = None) -> int:
    args = build_parser().parse_args(argv)
    host = host or Host()
    try:
        result = apply_update(host, args.target)
        print(result["message"])
        return 0
    except UpdateError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
