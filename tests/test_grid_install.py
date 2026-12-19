"""Managed grid install (os-pariah-bootstrap --mode new). Everything runs on a fake host."""

from __future__ import annotations

import json
import re

import pytest

from scripts import os_pariah_grid_install as grid

GOOD = {
    "grid_name": "Example Grid",
    "grid_domain": "example.org",
    "admin_first": "Grid",
    "admin_last": "Owner",
    "admin_password": "S3cret-pass!",
    "admin_email": "owner@example.org",
}


def _ga(**over):
    raw = {**GOOD, **over}
    ga, errors = grid.validate_grid_answers(raw)
    assert not errors, errors
    return ga


class FakeGridHost:
    def __init__(self, files=None):
        self.files = dict(files or {})
        self.written = {}
        self.meta = {}
        self.commands = []
        self.dotnet_installed = False
        self.dotnet_in_repos = True
        self.databases = ["information_schema", "mysql", "performance_schema", "sys"]
        self.lower_case = "1"
        self.sha = grid.TRANQUILLITY_SHA256
        self.firewalld_active = True
        self.account_created = False
        self.region_up = True
        self.slept = 0

    # Host API used by the installer
    def exists(self, path):
        return path in self.files or path in self.written

    def read_text(self, path):
        return self.written.get(path, self.files.get(path))

    def write_file(self, path, content, mode, owner, group):
        self.written[path] = content
        self.meta[path] = (mode, owner, group)

    def sleep(self, seconds):
        self.slept += seconds

    def run(self, cmd, *, input=None, cwd=None):
        self.commands.append({"cmd": list(cmd), "input": input, "cwd": cwd})
        joined = " ".join(cmd)
        if cmd[:2] == ["rpm", "-q"]:
            return (0 if self.dotnet_installed else 1), ""
        if "search" in cmd:
            return (0 if self.dotnet_in_repos else 104), ""
        if cmd[:3] == ["zypper", "--non-interactive", "lr"]:
            return 6, "repository not found"
        if cmd[0] == "mariadb":
            sql = input or ""
            if sql.startswith("SHOW DATABASES"):
                return 0, "\n".join(self.databases)
            if "lower_case_table_names" in sql and sql.startswith("SELECT"):
                return 0, self.lower_case
            if "UserAccounts" in sql:
                return 0, "1" if self.account_created else "0"
            if ".regions" in sql:
                return 0, "1" if self.region_up else "0"
            return 0, ""
        if cmd[0] == "sha256sum":
            return 0, f"{self.sha}  {cmd[1]}"
        if cmd[:2] == ["systemctl", "is-active"]:
            return (0 if self.firewalld_active else 3), ""
        if "--get-services" in cmd:
            return 0, "ssh dhcpv6-client"
        if "--get-default-zone" in cmd:
            return 0, "public"
        if "screen" in joined and "create user" in joined:
            self.account_created = True
        return 0, ""

    # helpers
    def ran(self, *prefix):
        return [c for c in self.commands if c["cmd"][: len(prefix)] == list(prefix)]


def _host(**kw):
    host = FakeGridHost(files={"/proc/meminfo": "MemTotal:        8000000 kB\n"})
    for key, value in kw.items():
        setattr(host, key, value)
    return host


def _install(host, ga=None):
    logs = []
    result = grid.install_grid(ga or _ga(), host, logs.append)
    return result, logs


# ------------------------------------------------------------------- validation


def test_good_answers_get_sensible_defaults():
    ga = _ga()
    assert ga.grid_nick == "EG"
    assert ga.robust_fqdn == "robust.example.org"
    assert ga.region_fqdn == "robust.example.org"
    assert ga.region_instance == "Welcome"
    assert ga.region_screen == "OpenSim-Welcome"
    assert ga.region_db == "opensim_welcome"
    assert "Example Grid" in ga.welcome_message


@pytest.mark.parametrize(
    "over, needle",
    [
        ({"grid_name": ""}, "grid_name"),
        ({"grid_domain": "nope"}, "grid_domain"),
        ({"robust_hostname": "a.b"}, "robust_hostname"),
        ({"admin_first": "Bad Name"}, "admin_first"),
        ({"admin_password": "has space 123"}, "admin_password"),
        ({"admin_password": "caret^inside1"}, "admin_password"),
        ({"admin_email": "x"}, "admin_email"),
        ({"region_port": 8002}, "different"),
        ({"region_port": 9500}, "9000-9300"),
        ({"region_location": "here"}, "region_location"),
        ({"region_name": "!!"}, "region_name"),
        ({"welcome_message": 'say "hi"'}, "welcome_message"),
    ],
)
def test_bad_answers_are_rejected(over, needle):
    ga, errors = grid.validate_grid_answers({**GOOD, **over})
    assert ga is None
    assert any(needle in e for e in errors), errors


def test_unknown_grid_keys_are_rejected():
    ga, errors = grid.validate_grid_answers({**GOOD, "mystery": 1})
    assert ga is None and "mystery" in errors[0]


def test_detects_existing_grid_markers():
    assert grid.detect_existing_grid(_host()) == []
    host = _host(
        files={
            "/home/opensim/.gridconf": "x",
            "/etc/systemd/system/robust@.service": "x",
        }
    )
    assert set(grid.detect_existing_grid(host)) == {
        "/home/opensim/.gridconf",
        "/etc/systemd/system/robust@.service",
    }


# ---------------------------------------------------------------------- install


def test_happy_path_installs_everything_in_order():
    host = _host()
    result, _ = _install(host)
    state = json.loads(host.written[grid.STATE_PATH])
    assert state["done"] == list(grid.STEP_IDS) and state["complete"]
    assert "robust_db_password" not in state and "region_db_password" not in state
    assert result["admin_uuid"] == state["admin_uuid"]
    assert result["region_screen"] == "OpenSim-Welcome"

    # .NET came from the distro repos: no Microsoft repo added.
    assert not host.ran(
        "zypper", "--non-interactive", "addrepo", "--refresh", grid.MICROSOFT_REPO_URL
    )
    install = host.ran(
        "zypper", "--non-interactive", "install", "--no-recommends", grid.DOTNET_PACKAGE
    )
    assert install and "mariadb" in install[0]["cmd"]

    # Build pipeline: verified download, patch, dotnet build as opensim, master link.
    build = f"{grid.BINARIES_DIR}/Build"
    assert host.ran("sha256sum")
    patch = host.ran("patch", "-p1", "--forward", "-i")
    assert patch and patch[0]["cwd"] == build
    dotnet = [c for c in host.commands if "dotnet" in c["cmd"] and "build" in c["cmd"]]
    assert dotnet and dotnet[0]["cmd"][:4] == ["runuser", "-u", "opensim", "--"]
    assert host.ran("ln", "-sfn", grid.BUILD_NAME, f"{grid.BINARIES_DIR}/master")

    # Services: Robust first, then the region; boot targets enabled.
    starts = [c["cmd"][3] for c in host.ran("systemctl", "enable", "--now")]
    assert starts == [
        "mariadb.service",
        "robust@main.service",
        "opensim@Welcome.service",
    ]
    assert host.ran("systemctl", "enable", "robust.target", "opensim.target")

    # Firewall: public services only, never the private Robust port.
    fw = " ".join(" ".join(c["cmd"]) for c in host.ran("firewall-cmd"))
    assert "os-robust" in fw and "os-regions" in fw and "8003" not in fw

    # Admin avatar typed into the Robust console with the pre-chosen UUID.
    create = [c for c in host.commands if "create user" in " ".join(c["cmd"])]
    assert create[0]["cmd"][:4] == ["runuser", "-u", "opensim", "--"]
    assert state["admin_uuid"] in create[0]["cmd"][-1]
    assert "Robust-main" in create[0]["cmd"]


def test_install_writes_rendered_configs_and_units():
    host = _host()
    _install(host)
    gridconf = host.written[grid.GRIDCONF_PATH]
    assert host.meta[grid.GRIDCONF_PATH] == (0o600, "opensim", "opensim")
    assert (
        "gridHostname=robust" in gridconf and "gridDomainname=example.org" in gridconf
    )
    assert re.search(r"^robustDBPass=\S{20,}$", gridconf, re.M)
    assert "${" not in gridconf  # systemd EnvironmentFile cannot expand references

    robust = host.written[grid.ROBUST_INI]
    assert 'gridname = "Example Grid"' in robust
    assert 'Region_Welcome = "DefaultRegion, DefaultHGRegion"' in robust
    assert "Database=${Environment|robustDBName}" in robust

    regions = host.written["/home/opensim/Configs/OpenSim/Welcome/Regions/Regions.ini"]
    state = json.loads(host.written[grid.STATE_PATH])
    assert f"RegionUUID = {state['region_uuid']}" in regions
    assert "ExternalHostName = robust.example.org" in regions
    local = host.written["/home/opensim/Configs/OpenSim/Welcome/local.ini"]
    assert 'DefaultEstateOwnerName = "Grid Owner"' in local

    defaults = host.written["/home/opensim/Configs/Defaults/OpenSim.ini"]
    assert 'PublicPort = "8002"' in defaults and 'gridname = "Example Grid"' in defaults

    for path, content in host.written.items():
        assert "@@" not in content, path

    unit = host.written["/etc/systemd/system/robust@.service"]
    assert host.meta["/etc/systemd/system/robust@.service"][1] == "root"
    assert f"ExecStart={grid.GRID_SHARE / 'bin'}/os-pariah-grid-run robust %i" in unit
    assert "User=opensim" in unit
    cnf = host.written[grid.MARIADB_CNF]
    assert "lower_case_table_names=1" in cnf and "innodb_buffer_pool_size=1953M" in cnf


def test_microsoft_repo_is_added_only_when_dotnet_is_missing():
    host = _host(dotnet_in_repos=False)
    _install(host)
    assert host.ran("rpm", "--import", grid.MICROSOFT_KEY_URL)
    assert host.ran(
        "zypper", "--non-interactive", "addrepo", "--refresh", grid.MICROSOFT_REPO_URL
    )


def test_sha_mismatch_stops_before_building():
    host = _host(sha="0" * 64)
    with pytest.raises(grid.GridInstallError, match="SHA256 mismatch"):
        _install(host)
    assert host.ran("rm", "-f")
    assert not [c for c in host.commands if "dotnet" in c["cmd"]]
    assert not host.ran("patch")
    state = json.loads(host.written[grid.STATE_PATH])
    assert "opensim_build" not in state["done"] and "mariadb" in state["done"]


def test_resume_skips_finished_steps_and_keeps_identities():
    host = _host(sha="0" * 64)
    with pytest.raises(grid.GridInstallError):
        _install(host)
    first = json.loads(host.written[grid.STATE_PATH])

    host.sha = grid.TRANQUILLITY_SHA256
    host.commands.clear()
    result, logs = _install(host)
    assert result["admin_uuid"] == first["admin_uuid"]
    assert not host.ran("zypper")
    assert not host.ran("useradd")
    assert not [
        c for c in host.commands if c["input"] and "CREATE DATABASE" in c["input"]
    ]
    assert any("mariadb: already done" in line for line in logs)
    gridconf = host.written[grid.GRIDCONF_PATH]
    assert f"robustDBPass={first['robust_db_password']}" in gridconf


def test_refuses_a_mariadb_that_already_holds_data():
    host = _host(databases=["mysql", "robust", "wordpress"])
    with pytest.raises(grid.GridInstallError, match="robust, wordpress"):
        _install(host)
    assert grid.MARIADB_CNF not in host.written
    assert not [c for c in host.commands if c["input"] and "CREATE USER" in c["input"]]


def test_lower_case_table_names_must_take_effect():
    host = _host(lower_case="0")
    with pytest.raises(grid.GridInstallError, match="lower_case_table_names"):
        _install(host)


def test_provisioning_sql_is_local_and_scoped():
    sql = grid.provisioning_sql(
        _ga(), {"robust_db_password": "a" * 24, "region_db_password": "b" * 24}
    )
    assert "'%'" not in sql
    assert "GRANT ALL ON `robust`.* TO 'robust'@'localhost'" in sql
    assert "GRANT ALL ON `opensim\\_%`.* TO 'region'@'127.0.0.1'" in sql
    assert "CREATE DATABASE IF NOT EXISTS `opensim_welcome`" in sql


def test_firewall_skipped_when_inactive_or_disabled():
    host = _host(firewalld_active=False)
    _install(host)
    assert not host.ran("firewall-cmd")
    host = _host()
    _install(host, _ga(firewall=False, region_port=9500))
    assert not host.ran("firewall-cmd")


def test_avatar_timeout_explains_how_to_attach():
    host = _host()
    host.run_original = host.run

    def run(cmd, **kw):
        code, out = host.run_original(cmd, **kw)
        host.account_created = False
        return code, out

    host.run = run
    with pytest.raises(grid.GridInstallError, match="screen -r Robust-main"):
        _install(host)


def test_region_must_register():
    host = _host(region_up=False)
    with pytest.raises(grid.GridInstallError, match="did not register"):
        _install(host)


def test_settings_seed_matches_portal_settings():
    from app.utils.schema import KNOWN_SETTINGS

    known = {k for fields in KNOWN_SETTINGS.values() for k in fields}
    seed = grid.settings_seed(_ga())
    assert set(seed) <= known
    assert seed["IAR_REGION_SCREEN"] == "OpenSim-Welcome"
    assert seed["robust_systemd_service"] == "robust@main.service"


# -------------------------------------------------------------------- templates


def test_shipped_templates_render_completely():
    ga = _ga()
    values = grid.template_values(
        ga, {"region_uuid": "00000000-0000-0000-0000-000000000001"}
    )
    templates = grid.GRID_SHARE / "templates"
    for path in [*templates.glob("*.ini"), *(templates / "Defaults").glob("*.ini")]:
        rendered = grid.render_template(path.read_text(encoding="utf-8"), values)
        assert "@@" not in rendered, path.name


def test_templates_carry_no_upstream_credentials():
    for path in grid.GRID_SHARE.rglob("*"):
        if path.is_file():
            text = path.read_text(encoding="utf-8", errors="ignore")
            assert not re.search(r"vivox_admin_password=\S", text), path
            assert "hippohost" not in text and "elysiumisles" not in text, path


def test_iar_patch_applies_with_p1_headers():
    patch = (
        grid.GRID_SHARE
        / "patches"
        / f"iarNoPasswd-tranquillity-{grid.TRANQUILLITY_VERSION}.patch"
    ).read_text(encoding="utf-8")
    headers = re.findall(r"^(---|\+\+\+) (\S+)", patch, re.M)
    assert headers
    for marker, path in headers:
        assert path.startswith("a/" if marker == "---" else "b/")


def test_units_keep_gridtools_names_the_portal_relies_on():
    units = grid.GRID_SHARE / "systemd"
    assert {p.name for p in units.iterdir()} == {
        "robust@.service",
        "opensim@.service",
        "robust.target",
        "opensim.target",
    }
    run = (grid.GRID_SHARE / "bin" / "os-pariah-grid-run").read_text(encoding="utf-8")
    assert 'screen_name="Robust-${inst}"' in run
    assert 'screen_name="OpenSim-${inst}"' in run


def test_unknown_placeholder_is_an_error():
    with pytest.raises(grid.GridInstallError):
        grid.render_template("x = @@NOPE@@", {})
