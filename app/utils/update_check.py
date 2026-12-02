"""Compare the installed portal version to the latest public GitHub Release.

Fail-open: network/API/parse errors return no update notice. Results are cached
on disk so Super Admin page loads do not hammer the GitHub API.
"""

from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass
from pathlib import Path

from app.utils.version import get_portal_version

GITHUB_REPO = "jjtkalt/OS-Pariah-Portal"
GITHUB_LATEST_URL = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
USER_AGENT = "OS-Pariah-Portal-UpdateCheck/1.0"
CACHE_TTL_SECONDS = 6 * 3600
DEFAULT_CACHE_PATH = "/var/lib/os-pariah/update_check_cache.json"

_VERSION_RE = re.compile(
    r"^v?(?P<major>\d+)\.(?P<minor>\d+)\.(?P<patch>\d+)"
    r"(?:-(?P<pre>[0-9A-Za-z.-]+))?(?:\+(?P<build>[0-9A-Za-z.-]+))?$"
)


@dataclass(frozen=True)
class PortalUpdate:
    local: str
    latest: str
    url: str
    available: bool


def normalize_version(raw: str) -> tuple[int, int, int] | None:
    """Return (major, minor, patch) or None if the string is not comparable."""
    text = (raw or "").strip()
    if not text or text == "unknown":
        return None
    # git describe: v1.2.4-3-gabcdef → use the tag portion before -N-g
    if re.search(r"-\d+-g[0-9a-f]+", text, re.I):
        text = text.split("-", 1)[0]
    # RPM style left in env rarely: 1.2.4-34 → take 1.2.4
    match = _VERSION_RE.match(text)
    if not match:
        # Try stripping a trailing -release number: 1.2.4-34
        head = text.split("-", 1)[0]
        match = _VERSION_RE.match(head if not head.startswith("v") else head)
        if not match and text.startswith("v"):
            match = _VERSION_RE.match(text)
    if not match:
        return None
    return (
        int(match.group("major")),
        int(match.group("minor")),
        int(match.group("patch")),
    )


def version_is_newer(candidate: str, current: str) -> bool:
    left = normalize_version(candidate)
    right = normalize_version(current)
    if left is None or right is None:
        return False
    return left > right


def display_version(raw: str) -> str:
    parts = normalize_version(raw)
    if parts is None:
        return (raw or "").strip() or "unknown"
    return f"{parts[0]}.{parts[1]}.{parts[2]}"


def _cache_path() -> Path:
    override = (os.environ.get("OS_PARIAH_UPDATE_CHECK_CACHE") or "").strip()
    return Path(override or DEFAULT_CACHE_PATH)


def _read_cache(path: Path, *, now: float | None = None) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return None
    if not isinstance(data, dict):
        return None
    fetched = data.get("fetched_at")
    if not isinstance(fetched, (int, float)):
        return None
    clock = time.time() if now is None else now
    if clock - float(fetched) > CACHE_TTL_SECONDS:
        return None
    return data


def _write_cache(path: Path, payload: dict) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(payload, sort_keys=True), encoding="utf-8")
        os.chmod(tmp, 0o640)
        tmp.replace(path)
    except OSError:
        pass


def fetch_latest_release(url: str = GITHUB_LATEST_URL) -> dict:
    """Return the GitHub releases/latest JSON object. Raises on failure."""
    request = urllib.request.Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": USER_AGENT,
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    with urllib.request.urlopen(request, timeout=8) as response:  # noqa: S310 - pinned host
        raw = response.read()
    data = json.loads(raw.decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError("GitHub latest release payload was not an object")
    return data


def get_portal_update(
    *,
    local_version: str | None = None,
    fetch=None,
    cache_path: Path | None = None,
    now: float | None = None,
) -> PortalUpdate | None:
    """Return update info when a newer release exists; otherwise None (fail-open)."""
    local = (
        local_version if local_version is not None else get_portal_version()
    ).strip()
    path = cache_path or _cache_path()
    clock = time.time() if now is None else now
    cached = _read_cache(path, now=clock)
    release = None
    if cached and cached.get("tag_name"):
        release = cached
    else:
        try:
            fetcher = fetch or fetch_latest_release
            release = fetcher()
            _write_cache(
                path,
                {
                    "fetched_at": clock,
                    "tag_name": release.get("tag_name"),
                    "html_url": release.get("html_url"),
                },
            )
        except (urllib.error.URLError, TimeoutError, ValueError, OSError, TypeError):
            return None

    latest_tag = str(release.get("tag_name") or "").strip()
    html_url = str(
        release.get("html_url") or f"https://github.com/{GITHUB_REPO}/releases/latest"
    ).strip()
    if not latest_tag or not version_is_newer(latest_tag, local):
        return None
    return PortalUpdate(
        local=display_version(local),
        latest=display_version(latest_tag),
        url=html_url,
        available=True,
    )


def portal_update_for_template() -> dict | None:
    """Safe for context processors: never raises; returns a plain dict or None."""
    try:
        info = get_portal_update()
    except Exception:  # noqa: BLE001 - banner must never break a page
        return None
    return asdict(info) if info else None
