"""Slice 1: GitHub Releases update-available check."""

from __future__ import annotations

import json

import pytest

from app.utils import update_check as uc
from app.utils.schema import PERM_MANAGE_SETTINGS, PERM_SUPER_ADMIN


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("1.2.4", (1, 2, 4)),
        ("v1.2.4", (1, 2, 4)),
        ("1.2.4-34", (1, 2, 4)),
        ("v1.2.4-3-gabcdef", (1, 2, 4)),
        ("unknown", None),
        ("", None),
        ("not-a-version", None),
    ],
)
def test_normalize_version(raw, expected):
    assert uc.normalize_version(raw) == expected


def test_version_is_newer():
    assert uc.version_is_newer("v1.2.5", "1.2.4")
    assert not uc.version_is_newer("1.2.4", "v1.2.4")
    assert not uc.version_is_newer("1.2.3", "1.2.4")
    assert not uc.version_is_newer("bad", "1.2.4")


def test_get_portal_update_when_newer(tmp_path):
    cache = tmp_path / "cache.json"

    def fetch():
        return {
            "tag_name": "v1.9.0",
            "html_url": "https://github.com/jjtkalt/OS-Pariah-Portal/releases/tag/v1.9.0",
        }

    info = uc.get_portal_update(
        local_version="1.2.4", fetch=fetch, cache_path=cache, now=1_700_000_000
    )
    assert info is not None
    assert info.available
    assert info.latest == "1.9.0"
    assert info.local == "1.2.4"
    assert "v1.9.0" in info.url
    cached = json.loads(cache.read_text(encoding="utf-8"))
    assert cached["tag_name"] == "v1.9.0"


def test_get_portal_update_when_current_or_older(tmp_path):
    def fetch():
        return {"tag_name": "v1.2.4", "html_url": "https://example.test/r"}

    assert (
        uc.get_portal_update(
            local_version="1.2.4", fetch=fetch, cache_path=tmp_path / "c.json"
        )
        is None
    )
    assert (
        uc.get_portal_update(
            local_version="1.3.0", fetch=fetch, cache_path=tmp_path / "c2.json"
        )
        is None
    )


def test_get_portal_update_fails_open_on_network_error(tmp_path):
    def fetch():
        raise TimeoutError("nope")

    assert (
        uc.get_portal_update(
            local_version="1.2.4", fetch=fetch, cache_path=tmp_path / "c.json"
        )
        is None
    )


def test_uses_cache_within_ttl(tmp_path):
    cache = tmp_path / "cache.json"
    cache.write_text(
        json.dumps(
            {
                "fetched_at": 1_700_000_000,
                "tag_name": "v9.9.9",
                "html_url": "https://example.test/r",
            }
        ),
        encoding="utf-8",
    )
    calls = {"n": 0}

    def fetch():
        calls["n"] += 1
        raise AssertionError("should not hit network")

    info = uc.get_portal_update(
        local_version="1.0.0",
        fetch=fetch,
        cache_path=cache,
        now=1_700_000_000 + 60,
    )
    assert info is not None and info.latest == "9.9.9"
    assert calls["n"] == 0


def test_banner_only_for_super_admin(client, app, monkeypatch):
    monkeypatch.setattr(
        "app.utils.update_check.portal_update_for_template",
        lambda: {
            "local": "1.2.4",
            "latest": "1.9.0",
            "url": "https://example.test/r",
            "available": True,
        },
    )
    # Non-admin: no banner
    response = client.get("/policies/")
    assert b"is available" not in response.data

    with client.session_transaction() as sess:
        sess["uuid"] = "admin-uuid"
        sess["name"] = "Admin"
        sess["permissions"] = PERM_MANAGE_SETTINGS  # not super
    response = client.get("/policies/")
    assert b"is available" not in response.data

    with client.session_transaction() as sess:
        sess["permissions"] = PERM_SUPER_ADMIN
    response = client.get("/policies/")
    assert b"v1.9.0" in response.data
    assert b"is available" in response.data


def test_dismiss_hides_banner_for_session(client, monkeypatch):
    monkeypatch.setattr(
        "app.utils.update_check.portal_update_for_template",
        lambda: {
            "local": "1.2.4",
            "latest": "1.9.0",
            "url": "https://example.test/r",
            "available": True,
        },
    )
    with client.session_transaction() as sess:
        sess["uuid"] = "admin-uuid"
        sess["permissions"] = PERM_SUPER_ADMIN
    assert b"is available" in client.get("/policies/").data
    client.get("/admin/settings/dismiss-update")
    assert b"is available" not in client.get("/policies/").data
