"""Slice 2: verified RPM self-update (functional / valid / successful)."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from app.utils.schema import PERM_MANAGE_SETTINGS, PERM_SUPER_ADMIN
from scripts import apply_portal_update as apply

RPM_NAME = "os-pariah-1.9.0-1.x86_64.rpm"
SHA_NAME = RPM_NAME + ".sha256"
RPM_BYTES = b"fake-rpm-payload-for-tests"
SHA_HEX = hashlib.sha256(RPM_BYTES).hexdigest()


class FakeHost:
    def __init__(self, *, euid=0):
        self.euid = euid
        self.files: dict[str, bytes] = {}
        self.commands: list[list[str]] = []
        self.json_payloads: dict[str, dict] = {}
        self.http_bytes: dict[str, bytes] = {}
        self.checksig_ok = True
        self.checksig_output = f"{RPM_NAME}: digests signatures OK pgp ok"
        self.rpm_install_code = 0
        self.restart_code = 0
        self._local_version = "1.2.4"

    def geteuid(self):
        return self.euid

    def exists(self, path):
        return str(path) in self.files

    def mkdir(self, path, mode=0o700):
        self.files.setdefault(str(path).rstrip("/") + "/.dir", b"")

    def write_bytes(self, path, data, mode=0o600):
        self.files[str(path)] = data

    def write_text(self, path, text, mode=0o640):
        self.write_bytes(path, text.encode("utf-8"), mode=mode)

    def read_text(self, path):
        return self.files[str(path)].decode("utf-8")

    def read_bytes(self, path):
        return self.files[str(path)]

    def unlink(self, path):
        self.files.pop(str(path), None)

    def http_get_json(self, url):
        if url not in self.json_payloads:
            raise OSError(f"no json for {url}")
        return self.json_payloads[url]

    def http_get_bytes(self, url):
        if url not in self.http_bytes:
            raise OSError(f"no bytes for {url}")
        return self.http_bytes[url]

    def run(self, cmd):
        self.commands.append(list(cmd))
        if cmd[:2] == ["rpm", "--checksig"]:
            if self.checksig_ok:
                return 0, self.checksig_output
            return 1, "NOKEY public key not found"
        if cmd[:2] == ["/usr/bin/rpm", "-Uvh"] or (
            len(cmd) >= 2 and cmd[0].endswith("rpm") and "-Uvh" in cmd
        ):
            return self.rpm_install_code, "" if self.rpm_install_code == 0 else "fail"
        if cmd[:3] == ["/bin/systemctl", "restart", "os-pariah.service"]:
            return self.restart_code, "" if self.restart_code == 0 else "fail"
        if cmd[:3] == ["rpm", "-q", "--qf"]:
            return 0, self._local_version
        return 0, ""

    def local_version(self):
        return self._local_version


def _release_json(*, include_rpm=True, include_sha=True, sha_name=SHA_NAME):
    assets = []
    if include_rpm:
        assets.append(
            {
                "name": RPM_NAME,
                "browser_download_url": f"https://github.com/example/releases/{RPM_NAME}",
            }
        )
    if include_sha:
        assets.append(
            {
                "name": sha_name,
                "browser_download_url": f"https://github.com/example/releases/{sha_name}",
            }
        )
    return {
        "tag_name": "v1.9.0",
        "html_url": "https://github.com/jjtkalt/OS-Pariah-Portal/releases/tag/v1.9.0",
        "assets": assets,
    }


def _ready_host(**kw) -> FakeHost:
    host = FakeHost(**kw)
    host.json_payloads[f"{apply.GITHUB_API}/releases/latest"] = _release_json()
    host.http_bytes[f"https://github.com/example/releases/{RPM_NAME}"] = RPM_BYTES
    host.http_bytes[f"https://github.com/example/releases/{SHA_NAME}"] = (
        f"{SHA_HEX}  {RPM_NAME}\n".encode()
    )
    return host


def _status(host: FakeHost) -> dict:
    return json.loads(host.read_text(apply.STATUS_PATH))


# ------------------------------------------------------------------- valid gates


def test_non_root_aborts_before_download_or_install():
    host = _ready_host(euid=1000)
    with pytest.raises(apply.UpdateError, match="must run as root"):
        apply.apply_update(host, "latest")
    assert host.commands == []
    assert not any(RPM_NAME in k for k in host.files)
    status = _status(host)
    assert status["ok"] is False
    assert "root" in status["message"].lower()


def test_missing_rpm_asset_aborts():
    host = _ready_host()
    host.json_payloads[f"{apply.GITHUB_API}/releases/latest"] = _release_json(
        include_rpm=False
    )
    with pytest.raises(apply.UpdateError, match="both an os-pariah"):
        apply.apply_update(host, "latest")
    assert not any("rpm -Uvh" in " ".join(c) for c in host.commands)
    assert _status(host)["state"] == "error"


def test_missing_sha_asset_aborts():
    host = _ready_host()
    host.json_payloads[f"{apply.GITHUB_API}/releases/latest"] = _release_json(
        include_sha=False
    )
    with pytest.raises(apply.UpdateError, match="both an os-pariah"):
        apply.apply_update(host, "latest")
    assert _status(host)["ok"] is False


def test_sha_name_must_match_rpm_sibling():
    host = _ready_host()
    host.json_payloads[f"{apply.GITHUB_API}/releases/latest"] = _release_json(
        sha_name="os-pariah-OTHER.rpm.sha256"
    )
    with pytest.raises(apply.UpdateError, match="does not match"):
        apply.apply_update(host, "latest")


def test_sha256_mismatch_aborts_before_install():
    host = _ready_host()
    host.http_bytes[f"https://github.com/example/releases/{SHA_NAME}"] = (
        b"0" * 64 + b"  " + RPM_NAME.encode() + b"\n"
    )
    with pytest.raises(apply.UpdateError, match="SHA256 mismatch"):
        apply.apply_update(host, "latest")
    assert not any("-Uvh" in c for cmd in host.commands for c in cmd)
    assert _status(host)["state"] == "error"


def test_signature_failure_aborts_before_install():
    host = _ready_host()
    host.checksig_ok = False
    with pytest.raises(apply.UpdateError, match="signature verification failed"):
        apply.apply_update(host, "latest")
    assert not any("-Uvh" in c for cmd in host.commands for c in cmd)
    assert "signing key" in _status(host)["message"].lower()


def test_digests_only_without_gpg_is_rejected():
    host = _ready_host()
    host.checksig_output = f"{RPM_NAME}: digests OK"
    with pytest.raises(apply.UpdateError, match="GPG/PGP"):
        apply.apply_update(host, "latest")
    assert not any("-Uvh" in c for cmd in host.commands for c in cmd)


def test_concurrent_lock_is_refused():
    host = _ready_host()
    host.write_text(apply.LOCK_PATH, "1\n")
    with pytest.raises(apply.UpdateError, match="in progress"):
        apply.apply_update(host, "latest")


# ---------------------------------------------------------- functional/successful


def test_happy_path_installs_and_restarts_in_order():
    host = _ready_host()
    result = apply.apply_update(host, "latest")
    assert result["ok"] is True
    assert result["state"] == "ok"
    assert result["local_version"] == "1.2.4"
    assert result["target"] == "v1.9.0"

    assert any(cmd[:2] == ["rpm", "--checksig"] for cmd in host.commands)
    assert any("-Uvh" in cmd for cmd in host.commands)
    assert any(
        cmd == ["/bin/systemctl", "restart", "os-pariah.service"]
        for cmd in host.commands
    )
    # Order: checksig before install before restart
    idx_sig = next(
        i for i, c in enumerate(host.commands) if c[:2] == ["rpm", "--checksig"]
    )
    idx_rpm = next(i for i, c in enumerate(host.commands) if "-Uvh" in c)
    idx_restart = next(
        i
        for i, c in enumerate(host.commands)
        if c == ["/bin/systemctl", "restart", "os-pariah.service"]
    )
    assert idx_sig < idx_rpm < idx_restart
    assert not host.exists(apply.LOCK_PATH)
    status = _status(host)
    assert status["ok"] is True
    assert "1.2.4" in status["message"] and "v1.9.0" in status["message"]


def test_main_returns_nonzero_on_failure(capsys):
    host = _ready_host(euid=1000)
    assert apply.main(["--target", "latest"], host=host) == 1
    assert "ERROR" in capsys.readouterr().err


def test_main_returns_zero_on_success(capsys):
    host = _ready_host()
    assert apply.main(["--target", "latest"], host=host) == 0
    assert "Updated" in capsys.readouterr().out


# ---------------------------------------------------------------- packaging / web


def test_packaging_apply_unit_and_sudoers_are_narrow():
    root = Path(__file__).resolve().parent.parent
    unit = (root / "packaging/os-pariah-apply-update.service").read_text(
        encoding="utf-8"
    )
    assert "Type=oneshot" in unit
    assert "User=root" in unit
    assert "apply_portal_update.py" in unit
    assert "Requires=os-pariah.service" not in unit  # on-demand, not pulled by master

    sudoers = (root / "packaging/os-pariah-worker.sudo").read_text(encoding="utf-8")
    assert "OS_PARIAH_UPDATE" in sudoers
    assert "systemctl start os-pariah-apply-update.service" in sudoers
    assert "systemctl restart os-pariah-apply-update" not in sudoers
    assert "zypper" not in sudoers
    assert "rpm -Uvh" not in sudoers

    spec = (root / "packaging/os-pariah.spec").read_text(encoding="utf-8")
    assert "os-pariah-apply-update.service" in spec


def test_apply_endpoint_requires_super_admin_and_confirmation(client):
    with client.session_transaction() as sess:
        sess["uuid"] = "u"
        sess["permissions"] = PERM_MANAGE_SETTINGS
    denied = client.post("/admin/settings/apply-update", data={"confirm": "UPDATE"})
    assert denied.status_code == 302  # bounced by rbac

    with client.session_transaction() as sess:
        sess["permissions"] = PERM_SUPER_ADMIN
    bad = client.post("/admin/settings/apply-update", data={"confirm": "nope"})
    assert bad.status_code == 400
    assert b"UPDATE" in bad.data


def test_apply_endpoint_starts_only_fixed_oneshot(client, monkeypatch):
    logged = []
    monkeypatch.setattr(
        "app.blueprints.admin.routes.log_audit_action",
        lambda action, details, *a: logged.append((action, details)),
    )
    runs = []

    def fake_run(cmd, **kwargs):
        runs.append(list(cmd))
        return MagicMock(returncode=0, stdout="", stderr="")

    monkeypatch.setattr("app.blueprints.admin.routes.subprocess.run", fake_run)

    with client.session_transaction() as sess:
        sess["uuid"] = "admin"
        sess["name"] = "Admin"
        sess["permissions"] = PERM_SUPER_ADMIN

    ok = client.post("/admin/settings/apply-update", data={"confirm": "UPDATE"})
    assert ok.status_code == 200
    assert ok.get_json()["status"] == "success"
    assert runs == [
        [
            "/usr/bin/sudo",
            "-n",
            "/bin/systemctl",
            "start",
            "os-pariah-apply-update.service",
        ]
    ]
    assert logged and logged[0][0] == "Portal Update"


def test_settings_page_shows_apply_ui_for_super_admin(client, monkeypatch):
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
        sess["uuid"] = "admin"
        sess["permissions"] = PERM_SUPER_ADMIN
    page = client.get("/admin/settings")
    assert page.status_code == 200
    assert b"Apply update to v1.9.0" in page.data
    assert b"Type UPDATE to confirm" in page.data
