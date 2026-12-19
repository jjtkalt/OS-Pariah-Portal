"""Managed grid install for ``os-pariah-bootstrap --mode new`` (virgin openSUSE Leap 16).

Installs MariaDB, .NET 8, a pinned and SHA256-verified NGC-Tranquillity build, the
GridTools-compatible layout under /home/opensim, Robust + one region as systemd units,
firewalld services, and the first admin avatar (which becomes ADMIN_UUID).

Root-only. Loaded by scripts/os_pariah_bootstrap.py by file path and never imported by
the Flask app (tests enforce this): the web portal must not be able to install or
reconfigure OpenSim. Every system call goes through the bootstrap ``Host`` object so the
whole flow runs against a fake host in tests.

Each step records completion in STATE_PATH, so an interrupted install resumes where it
stopped; generated secrets live there (0600 root) until the install finishes.
"""

from __future__ import annotations

import dataclasses
import json
import re
import secrets
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

TRANQUILLITY_VERSION = "0.9.3.9333"
TRANQUILLITY_URL = (
    "https://github.com/OpenSim-NGC/OpenSim-Tranquillity/archive/refs/tags/"
    f"tranquillity-{TRANQUILLITY_VERSION}.tar.gz"
)
TRANQUILLITY_SHA256 = "ef9d17808eacfa35cc04eb6c92b2f13ce59db73f6625bdb5d96f84c1f970f21f"

DOTNET_PACKAGE = "dotnet-sdk-8.0"
MICROSOFT_REPO_URL = "https://packages.microsoft.com/config/sles/16/prod.repo"
MICROSOFT_KEY_URL = "https://packages.microsoft.com/keys/microsoft-2025.asc"
PACKAGES = ("mariadb", "mariadb-client", "screen", "patch", "tar", "gzip", "curl")
OPTIONAL_PACKAGES = ("libgdiplus0",)

OPENSIM_USER = "opensim"
OPENSIM_HOME = "/home/opensim"
BINARIES_DIR = f"{OPENSIM_HOME}/Binaries"
CONFIGS_DIR = f"{OPENSIM_HOME}/Configs"
GRIDCONF_PATH = f"{OPENSIM_HOME}/.gridconf"
ROBUST_INSTANCE = "main"
ROBUST_INI = f"{CONFIGS_DIR}/Robust/{ROBUST_INSTANCE}"
BUILD_NAME = f"opensim-tranquillity-{TRANQUILLITY_VERSION}"
UNIT_DIR = "/etc/systemd/system"
MARIADB_CNF = "/etc/my.cnf.d/opensim.cnf"
STATE_PATH = "/var/lib/os-pariah/grid-install.json"
ROBUST_DB = "robust"
ROBUST_DB_USER = "robust"
REGION_DB_USER = "region"
DB_HOSTS = ("localhost", "127.0.0.1", "::1")

GRID_SHARE = Path(__file__).resolve().parent.parent / "packaging" / "grid"

OPENSIM_DIRS = (
    OPENSIM_HOME,
    BINARIES_DIR,
    CONFIGS_DIR,
    f"{CONFIGS_DIR}/Defaults",
    f"{CONFIGS_DIR}/Robust",
    f"{CONFIGS_DIR}/OpenSim",
    f"{OPENSIM_HOME}/Log",
    f"{OPENSIM_HOME}/MapTiles",
    f"{OPENSIM_HOME}/FSAssets",
    f"{OPENSIM_HOME}/FSAssets/data",
    f"{OPENSIM_HOME}/FSAssets/tmp",
    f"{OPENSIM_HOME}/Backups",
    f"{OPENSIM_HOME}/Backups/IARs",
    f"{OPENSIM_HOME}/Backups/OARs",
    f"{OPENSIM_HOME}/Backups/Regions",
    f"{OPENSIM_HOME}/Backups/Robust",
)

# Anything here means a grid already lives on this host: new mode refuses to run.
EXISTING_GRID_MARKERS = (
    f"{OPENSIM_HOME}/.gridconf",
    f"{OPENSIM_HOME}/GridTools",
    f"{BINARIES_DIR}/master",
    f"{CONFIGS_DIR}/Robust",
    f"{CONFIGS_DIR}/OpenSim",
    f"{UNIT_DIR}/robust@.service",
    f"{UNIT_DIR}/opensim@.service",
    "/usr/lib/systemd/system/robust@.service",
    "/usr/lib/systemd/system/opensim@.service",
)

FIREWALL_SERVICES = {
    "os-robust": ("OS Robust", "8000-8002"),
    "os-regions": ("OS Regions", "9000-9300"),
}

SYSTEM_DATABASES = {
    "information_schema",
    "mysql",
    "performance_schema",
    "sys",
    "test",
    "os_pariah",
}

STEP_IDS = (
    "packages",
    "opensim_user",
    "directories",
    "mariadb",
    "opensim_build",
    "configs",
    "units",
    "firewall",
    "robust",
    "admin_avatar",
    "region",
)

GRID_ANSWER_KEYS = {
    "grid_name",
    "grid_nick",
    "grid_domain",
    "robust_hostname",
    "region_hostname",
    "robust_public_port",
    "robust_private_port",
    "region_name",
    "region_location",
    "region_port",
    "admin_first",
    "admin_last",
    "admin_password",
    "admin_email",
    "welcome_message",
    "dst_zone",
    "firewall",
}

_HOST_RE = re.compile(
    r"^(?=.{1,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$"
)
_LABEL_RE = re.compile(r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$")
_GRID_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._'-]{0,63}$")
_NICK_RE = re.compile(r"^[A-Za-z0-9]{1,16}$")
_AVATAR_NAME_RE = re.compile(r"^[A-Za-z0-9]{1,31}$")
_REGION_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _-]{0,62}$")
_LOCATION_RE = re.compile(r"^\d{1,5},\d{1,5}$")
# Typed into the Robust console through screen: no whitespace, quotes, ^ or backslash.
_ADMIN_PASSWORD_RE = re.compile(r"^[A-Za-z0-9!@#%&*()_+=.,:;?~-]{8,64}$")
_EMAIL_RE = re.compile(r"^[^@\s\"'\\^]+@[^@\s\"'\\^]+\.[^@\s\"'\\^]+$")
_MESSAGE_RE = re.compile(r"^[^\"\r\n\\]{0,200}$")
_DST_RE = re.compile(r"^[A-Za-z0-9_/+-]+(;[^\"\r\n\\]{1,64})?$")


class GridInstallError(Exception):
    """A problem the admin can fix; message is shown verbatim."""


@dataclass
class GridAnswers:
    grid_name: str = ""
    grid_nick: str = ""
    grid_domain: str = ""
    robust_hostname: str = "robust"
    region_hostname: str = ""
    robust_public_port: int = 8002
    robust_private_port: int = 8003
    region_name: str = "Welcome"
    region_location: str = "1000,1000"
    region_port: int = 9000
    admin_first: str = ""
    admin_last: str = ""
    admin_password: str = ""
    admin_email: str = ""
    welcome_message: str = ""
    dst_zone: str = "America/Los_Angeles;Pacific Standard Time"
    firewall: bool = True

    @property
    def robust_fqdn(self) -> str:
        return f"{self.robust_hostname}.{self.grid_domain}"

    @property
    def region_fqdn(self) -> str:
        return f"{self.region_hostname or self.robust_hostname}.{self.grid_domain}"

    @property
    def region_instance(self) -> str:
        return re.sub(r"[^A-Za-z0-9]", "", self.region_name)

    @property
    def region_screen(self) -> str:
        return f"OpenSim-{self.region_instance}"

    @property
    def region_db(self) -> str:
        # lower_case_table_names=1 stores database names in lower case.
        return f"opensim_{self.region_instance}".lower()


def validate_grid_answers(raw) -> tuple[GridAnswers | None, list[str]]:
    """Return (answers, errors). Errors are plain sentences for the admin."""
    if not isinstance(raw, dict):
        return None, ["grid must be a JSON object of new-grid answers."]
    errors: list[str] = []
    unknown = sorted(set(raw) - GRID_ANSWER_KEYS)
    if unknown:
        return None, [f"Unknown grid answer(s): {', '.join(unknown)}"]
    ga = GridAnswers()
    for key, value in raw.items():
        setattr(ga, key, value)

    ga.grid_name = str(ga.grid_name).strip()
    if not _GRID_NAME_RE.match(ga.grid_name):
        errors.append(
            "grid.grid_name is required: up to 64 letters, digits, spaces and ._'-"
        )
    if not ga.grid_nick and ga.grid_name:
        ga.grid_nick = (
            "".join(w[0] for w in re.split(r"[\s._'-]+", ga.grid_name) if w)[:16]
            or "GRID"
        )
    if not _NICK_RE.match(str(ga.grid_nick)):
        errors.append("grid.grid_nick must be 1-16 letters or digits.")

    ga.grid_domain = str(ga.grid_domain).strip().lower()
    if not _HOST_RE.match(ga.grid_domain):
        errors.append("grid.grid_domain must look like example.com.")
    ga.robust_hostname = str(ga.robust_hostname).strip().lower()
    if not _LABEL_RE.match(ga.robust_hostname):
        errors.append("grid.robust_hostname must be a single DNS label, e.g. robust.")
    ga.region_hostname = str(ga.region_hostname or "").strip().lower()
    if ga.region_hostname and not _LABEL_RE.match(ga.region_hostname):
        errors.append("grid.region_hostname must be a single DNS label.")

    ports = {}
    for key in ("robust_public_port", "robust_private_port", "region_port"):
        try:
            port = int(getattr(ga, key))
        except (TypeError, ValueError):
            errors.append(f"grid.{key} must be a number.")
            continue
        if not 1024 <= port <= 65535:
            errors.append(f"grid.{key} must be between 1024 and 65535.")
        setattr(ga, key, port)
        ports[key] = port
    if len(set(ports.values())) != len(ports):
        errors.append("grid ports must all be different.")
    if (
        ga.firewall
        and "region_port" in ports
        and not 9000 <= ports["region_port"] <= 9300
    ):
        errors.append(
            "grid.region_port must be within 9000-9300 (the os-regions firewall range)."
        )

    ga.region_name = str(ga.region_name).strip()
    if not _REGION_NAME_RE.match(ga.region_name) or not ga.region_instance:
        errors.append(
            "grid.region_name must be up to 63 letters, digits, spaces, '_' or '-'."
        )
    if not _LOCATION_RE.match(str(ga.region_location)):
        errors.append("grid.region_location must look like 1000,1000.")

    for key in ("admin_first", "admin_last"):
        if not _AVATAR_NAME_RE.match(str(getattr(ga, key))):
            errors.append(f"grid.{key} is required: 1-31 letters or digits.")
    if not _ADMIN_PASSWORD_RE.match(str(ga.admin_password)):
        errors.append(
            "grid.admin_password must be 8-64 characters from letters, digits and "
            "!@#%&*()_+=.,:;?~- (no spaces or quotes)."
        )
    if not _EMAIL_RE.match(str(ga.admin_email)):
        errors.append("grid.admin_email must be a valid email address.")
    if not ga.welcome_message and ga.grid_name:
        ga.welcome_message = f"Welcome to {ga.grid_name}, <USERNAME>!"
    if not _MESSAGE_RE.match(str(ga.welcome_message)):
        errors.append("grid.welcome_message must be one line without quotes.")
    if not _DST_RE.match(str(ga.dst_zone)):
        errors.append(
            "grid.dst_zone must look like America/Los_Angeles;Pacific Standard Time."
        )
    ga.firewall = bool(ga.firewall)
    return (ga if not errors else None), errors


def detect_existing_grid(host) -> list[str]:
    """Paths that show an OpenSim grid is already installed on this host."""
    return [path for path in EXISTING_GRID_MARKERS if host.exists(path)]


def settings_seed(ga: GridAnswers) -> dict[str, str]:
    """Portal settings that match the grid we installed (applied once by migrate.py)."""
    return {
        "grid_name": ga.grid_name,
        "grid_domain": ga.grid_domain,
        "robust_protocol": "http",
        "robust_subdomain": ga.robust_hostname,
        "robust_public_port": str(ga.robust_public_port),
        "robust_private_port": str(ga.robust_private_port),
        "IAR_REGION_SCREEN": ga.region_screen,
        "robust_main_ini_path": ROBUST_INI,
        "robust_systemd_service": f"robust@{ROBUST_INSTANCE}.service",
    }


def build_grid_plan(ga: GridAnswers) -> list[tuple[str, str, dict]]:
    """(kind, summary, detail) for the dry run, in execution order."""
    inst = ga.region_instance
    return [
        (
            "package",
            f"zypper install {DOTNET_PACKAGE} {' '.join(PACKAGES)} (adds the Microsoft "
            f"repository {MICROSOFT_REPO_URL} only if {DOTNET_PACKAGE} is not available)",
            {},
        ),
        (
            "command",
            f"Create the {OPENSIM_USER} account (home {OPENSIM_HOME}, locked password)",
            {},
        ),
        (
            "file",
            f"Create the GridTools layout under {OPENSIM_HOME}",
            {"paths": list(OPENSIM_DIRS)},
        ),
        (
            "sql",
            f"Start MariaDB, refuse if it already holds grid databases, write {MARIADB_CNF} "
            "(lower_case_table_names=1, utf8mb4, localhost only), remove anonymous users "
            f"and the test database, create {ROBUST_DB} and {ga.region_db} with local "
            f"accounts {ROBUST_DB_USER} and {REGION_DB_USER}",
            {},
        ),
        (
            "build",
            f"Download NGC-Tranquillity {TRANQUILLITY_VERSION}, verify SHA256 "
            f"{TRANQUILLITY_SHA256[:16]}..., apply the IAR no-password patch, dotnet build "
            f"(several minutes), install as {BINARIES_DIR}/master",
            {"url": TRANQUILLITY_URL, "sha256": TRANQUILLITY_SHA256},
        ),
        (
            "file",
            f"Write {GRIDCONF_PATH} (0600), {CONFIGS_DIR}/Defaults/*.ini, {ROBUST_INI}, "
            f"{CONFIGS_DIR}/OpenSim/{inst}/local.ini and Regions/Regions.ini "
            f"(grid '{ga.grid_name}', robust http://{ga.robust_fqdn}:{ga.robust_public_port}, "
            f"region '{ga.region_name}' at {ga.region_location} on port {ga.region_port})",
            {},
        ),
        (
            "file",
            f"Install robust@.service, opensim@.service, robust.target, opensim.target into "
            f"{UNIT_DIR}; daemon-reload",
            {},
        ),
        (
            "command",
            (
                "firewalld (if running): add services os-robust (8000-8002) and os-regions "
                "(9000-9300) to the default zone; the private ports stay closed"
            )
            if ga.firewall
            else "Firewall: skipped (firewall=false)",
            {},
        ),
        (
            "command",
            f"systemctl enable --now robust@{ROBUST_INSTANCE}.service; wait for "
            f"http://127.0.0.1:{ga.robust_public_port}/get_grid_info",
            {},
        ),
        (
            "command",
            f"Create admin avatar {ga.admin_first} {ga.admin_last} on the Robust console "
            "(its UUID becomes ADMIN_UUID)",
            {},
        ),
        (
            "command",
            f"systemctl enable --now opensim@{inst}.service; wait for region "
            f"'{ga.region_name}' to register",
            {},
        ),
    ]


def render_template(text: str, values: dict[str, str]) -> str:
    for key, value in values.items():
        text = text.replace(f"@@{key}@@", str(value))
    leftover = re.findall(r"@@[A-Z_]+@@", text)
    if leftover:
        raise GridInstallError(
            f"Template placeholders not filled: {sorted(set(leftover))}"
        )
    return text


def template_values(ga: GridAnswers, state: dict) -> dict[str, str]:
    return {
        "GRID_NAME": ga.grid_name,
        "GRID_NICK": ga.grid_nick,
        "WELCOME_MESSAGE": ga.welcome_message,
        "DST_ZONE": ga.dst_zone,
        "DEFAULT_REGION_KEY": "Region_" + ga.region_name.replace(" ", "_"),
        "ROBUST_PUBLIC_PORT": ga.robust_public_port,
        "ROBUST_PRIVATE_PORT": ga.robust_private_port,
        "REGION_NAME": ga.region_name,
        "REGION_INSTANCE": ga.region_instance,
        "REGION_UUID": state["region_uuid"],
        "REGION_LOCATION": ga.region_location,
        "REGION_PORT": ga.region_port,
        "REGION_EXTERNAL_HOST": ga.region_fqdn,
        "ESTATE_NAME": f"{ga.grid_name} Estate",
        "ADMIN_FIRST": ga.admin_first,
        "ADMIN_LAST": ga.admin_last,
    }


def render_gridconf(ga: GridAnswers, state: dict) -> str:
    """Flat KEY=value lines: valid for both `source` (GridTools) and systemd."""
    values = {
        "robustProg": "Robust",
        "regionProg": "OpenSim",
        "minimumPort": "9000",
        "defaultBinary": "master",
        "baseDir": OPENSIM_HOME,
        "serviceName": OPENSIM_USER,
        "gridHostname": ga.robust_hostname,
        "gridDomainname": ga.grid_domain,
        "gridPort": str(ga.robust_public_port),
        "gridPrivatePort": str(ga.robust_private_port),
        "localRegionHost": ga.region_hostname or ga.robust_hostname,
        "robustDBHost": "127.0.0.1",
        "robustDBName": ROBUST_DB,
        "robustDBUser": ROBUST_DB_USER,
        "robustDBPass": state["robust_db_password"],
        "regionDBHost": "localhost",
        "regionDBUser": REGION_DB_USER,
        "regionDBPass": state["region_db_password"],
        "GridURI": f"{ga.robust_fqdn}:{ga.robust_public_port}",
        "ExternalHostname": ga.region_fqdn,
        "backupsDir": f"{OPENSIM_HOME}/Backups",
        "binariesDir": BINARIES_DIR,
        "configsDir": CONFIGS_DIR,
        "regionsDir": f"{CONFIGS_DIR}/OpenSim",
        "robustsDir": f"{CONFIGS_DIR}/Robust",
    }
    lines = [
        "# Grid facts for Robust/region processes, written by os-pariah-bootstrap."
    ]
    lines += [f"{k}={v}" for k, v in values.items()]
    return "\n".join(lines) + "\n"


def mariadb_cnf(host) -> str:
    """Buffer pool = a quarter of RAM, clamped to 256M..4G."""
    mem_kb = 0
    try:
        for line in host.read_text("/proc/meminfo").splitlines():
            if line.startswith("MemTotal:"):
                mem_kb = int(line.split()[1])
                break
    except Exception:  # noqa: BLE001 - fall back to the minimum
        mem_kb = 0
    pool_mb = max(256, min(4096, mem_kb // 4096))
    text = (GRID_SHARE / "templates" / "opensim.cnf").read_text(encoding="utf-8")
    return render_template(text, {"INNODB_BUFFER_POOL": f"{pool_mb}M"})


def provisioning_sql(ga: GridAnswers, state: dict) -> str:
    """Grid databases and accounts. Passwords are token_urlsafe (no quoting issues)."""
    robust_pw = state["robust_db_password"]
    region_pw = state["region_db_password"]
    statements = [
        "DELETE FROM mysql.global_priv WHERE User = ''",
        "DROP DATABASE IF EXISTS test",
        "DELETE FROM mysql.db WHERE Db = 'test' OR Db = 'test\\\\_%'",
        "FLUSH PRIVILEGES",
        f"CREATE DATABASE IF NOT EXISTS `{ROBUST_DB}` CHARACTER SET utf8mb4",
        f"CREATE DATABASE IF NOT EXISTS `{ga.region_db}` CHARACTER SET utf8mb4",
    ]
    for db_host in DB_HOSTS:
        statements += [
            f"CREATE USER IF NOT EXISTS '{ROBUST_DB_USER}'@'{db_host}' IDENTIFIED BY '{robust_pw}'",
            f"ALTER USER '{ROBUST_DB_USER}'@'{db_host}' IDENTIFIED BY '{robust_pw}'",
            f"GRANT ALL ON `{ROBUST_DB}`.* TO '{ROBUST_DB_USER}'@'{db_host}'",
            f"CREATE USER IF NOT EXISTS '{REGION_DB_USER}'@'{db_host}' IDENTIFIED BY '{region_pw}'",
            f"ALTER USER '{REGION_DB_USER}'@'{db_host}' IDENTIFIED BY '{region_pw}'",
            f"GRANT ALL ON `opensim\\_%`.* TO '{REGION_DB_USER}'@'{db_host}'",
        ]
    statements.append("FLUSH PRIVILEGES")
    return ";\n".join(statements) + ";\n"


# ------------------------------------------------------------------------ install


class _Installer:
    def __init__(self, ga: GridAnswers, host, log):
        self.ga = ga
        self.host = host
        self.log = log
        self.sleep = getattr(host, "sleep", time.sleep)
        self.state = self._load_state()

    # -- helpers --------------------------------------------------------------

    def _load_state(self) -> dict:
        state: dict = {}
        if self.host.exists(STATE_PATH):
            try:
                state = json.loads(self.host.read_text(STATE_PATH))
            except ValueError as exc:
                raise GridInstallError(
                    f"{STATE_PATH} is not valid JSON: {exc}"
                ) from exc
        state.setdefault("version", 1)
        state.setdefault("done", [])
        state.setdefault("admin_uuid", str(uuid.uuid4()))
        state.setdefault("region_uuid", str(uuid.uuid4()))
        state.setdefault("robust_db_password", secrets.token_urlsafe(24))
        state.setdefault("region_db_password", secrets.token_urlsafe(24))
        return state

    def _save_state(self) -> None:
        self.host.write_file(
            STATE_PATH, json.dumps(self.state, indent=2) + "\n", 0o600, "root", "root"
        )

    def run(self, cmd, what: str, **kw) -> str:
        code, out = self.host.run(cmd, **kw)
        if code != 0:
            raise GridInstallError(f"{what} failed (exit {code}): {out[-2000:]}")
        return out

    def ok(self, cmd, **kw) -> bool:
        return self.host.run(cmd, **kw)[0] == 0

    def sql(self, statements: str, what: str) -> str:
        return self.run(
            ["mariadb", "--batch", "--skip-column-names"], what, input=statements
        )

    def as_opensim(self, cmd: list[str]) -> list[str]:
        return ["runuser", "-u", OPENSIM_USER, "--", *cmd]

    def install_file(
        self, path: str, content: str, mode: int = 0o644, owner: str = OPENSIM_USER
    ) -> None:
        self.host.write_file(
            path, content, mode, owner, owner if owner != "root" else "root"
        )

    def share(self, rel: str) -> str:
        return (GRID_SHARE / rel).read_text(encoding="utf-8")

    def wait_for(self, check, what: str, timeout: int, interval: int = 5) -> None:
        deadline = timeout
        while deadline > 0:
            if check():
                return
            self.sleep(interval)
            deadline -= interval
        raise GridInstallError(what)

    # -- steps ----------------------------------------------------------------

    def step_packages(self):
        search = ["zypper", "--non-interactive", "search", "--match-exact"]
        if not self.ok(["rpm", "-q", DOTNET_PACKAGE]) and not self.ok(
            [*search, DOTNET_PACKAGE]
        ):
            self.log(f"Adding the Microsoft repository for {DOTNET_PACKAGE}...")
            self.run(
                ["rpm", "--import", MICROSOFT_KEY_URL],
                "Importing the Microsoft key",
            )
            if not self.ok(
                ["zypper", "--non-interactive", "lr", "packages-microsoft-com-prod"]
            ):
                self.run(
                    [
                        "zypper",
                        "--non-interactive",
                        "addrepo",
                        "--refresh",
                        MICROSOFT_REPO_URL,
                    ],
                    "Adding the Microsoft repository",
                )
            self.run(
                ["zypper", "--non-interactive", "--gpg-auto-import-keys", "refresh"],
                "zypper refresh",
            )
        self.run(
            [
                "zypper",
                "--non-interactive",
                "install",
                "--no-recommends",
                DOTNET_PACKAGE,
                *PACKAGES,
            ],
            "Package install",
        )
        for pkg in OPTIONAL_PACKAGES:
            if not self.ok(
                ["zypper", "--non-interactive", "install", "--no-recommends", pkg]
            ):
                self.log(
                    f"Optional package {pkg} is not available; map tiles may be limited."
                )

    def step_opensim_user(self):
        if not self.ok(["getent", "group", OPENSIM_USER]):
            self.run(["groupadd", "-r", OPENSIM_USER], "groupadd opensim")
        if not self.ok(["id", "-u", OPENSIM_USER]):
            self.run(
                [
                    "useradd",
                    "-M",
                    "-g",
                    OPENSIM_USER,
                    "-d",
                    OPENSIM_HOME,
                    "-s",
                    "/bin/bash",
                    "-c",
                    "OpenSimulator",
                    OPENSIM_USER,
                ],
                "useradd opensim",
            )
            self.run(["passwd", "-l", OPENSIM_USER], "Locking the opensim password")

    def step_directories(self):
        for path in OPENSIM_DIRS:
            self.run(
                [
                    "install",
                    "-d",
                    "-o",
                    OPENSIM_USER,
                    "-g",
                    OPENSIM_USER,
                    "-m",
                    "0755",
                    path,
                ],
                f"Creating {path}",
            )
        # The RPM pre-creates /home/opensim (root-owned) for portal cache/backup dirs.
        self.run(
            ["chown", f"{OPENSIM_USER}:{OPENSIM_USER}", OPENSIM_HOME],
            "chown /home/opensim",
        )

    def step_mariadb(self):
        self.run(
            ["systemctl", "enable", "--now", "mariadb.service"], "Starting MariaDB"
        )
        out = self.sql("SHOW DATABASES;\n", "Listing databases")
        ours = (
            {ROBUST_DB, self.ga.region_db}
            if self.state.get("mariadb_provisioned")
            else set()
        )
        foreign = sorted(
            {d.strip() for d in out.splitlines() if d.strip()} - SYSTEM_DATABASES - ours
        )
        if foreign:
            raise GridInstallError(
                "MariaDB on this host already holds databases "
                f"({', '.join(foreign)}). New-grid mode only provisions an empty MariaDB; "
                "for an existing grid run os-pariah-bootstrap --mode existing."
            )
        self.install_file(MARIADB_CNF, mariadb_cnf(self.host), 0o644, "root")
        self.run(["systemctl", "restart", "mariadb.service"], "Restarting MariaDB")
        lctn = self.sql(
            "SELECT @@lower_case_table_names;\n", "Checking MariaDB settings"
        ).strip()
        if lctn != "1":
            raise GridInstallError(
                f"MariaDB reports lower_case_table_names={lctn!r} after writing {MARIADB_CNF}; "
                "OpenSim needs 1. Check for an overriding my.cnf setting."
            )
        self.state["mariadb_provisioned"] = True
        self._save_state()
        self.sql(
            provisioning_sql(self.ga, self.state),
            "Creating grid databases and accounts",
        )

    def step_opensim_build(self):
        target = f"{BINARIES_DIR}/{BUILD_NAME}"
        if self.host.exists(f"{target}/Robust.dll"):
            self.log(f"{target} already built.")
        else:
            tarball = f"{BINARIES_DIR}/tranquillity-{TRANQUILLITY_VERSION}.tar.gz"
            build = f"{BINARIES_DIR}/Build"
            self.log(f"Downloading NGC-Tranquillity {TRANQUILLITY_VERSION}...")
            self.run(
                ["curl", "-fsSL", "--retry", "3", "-o", tarball, TRANQUILLITY_URL],
                "Downloading NGC-Tranquillity",
            )
            digest = self.run(["sha256sum", tarball], "Hashing the download").split()[
                0:1
            ]
            if digest != [TRANQUILLITY_SHA256]:
                self.host.run(["rm", "-f", tarball])
                raise GridInstallError(
                    f"SHA256 mismatch for {TRANQUILLITY_URL}: expected {TRANQUILLITY_SHA256}, "
                    f"got {digest[0] if digest else 'nothing'}. The download was deleted."
                )
            self.run(["rm", "-rf", build], "Cleaning the build directory")
            self.run(
                ["install", "-d", "-o", OPENSIM_USER, "-g", OPENSIM_USER, build],
                "Creating Build",
            )
            self.run(
                [
                    "tar",
                    "xzf",
                    tarball,
                    "-C",
                    build,
                    "--strip-components=1",
                    "--no-same-owner",
                ],
                "Extracting NGC-Tranquillity",
            )
            patch = str(
                GRID_SHARE
                / "patches"
                / f"iarNoPasswd-tranquillity-{TRANQUILLITY_VERSION}.patch"
            )
            self.run(
                ["patch", "-p1", "--forward", "-i", patch],
                "Applying the IAR patch",
                cwd=build,
            )
            self.run(
                ["chown", "-R", f"{OPENSIM_USER}:{OPENSIM_USER}", build], "chown Build"
            )
            self.log("Building OpenSim (dotnet build); this takes several minutes...")
            self.run(
                self.as_opensim(
                    [
                        "env",
                        f"HOME={OPENSIM_HOME}",
                        "DOTNET_CLI_TELEMETRY_OPTOUT=1",
                        "dotnet",
                        "build",
                        "--configuration",
                        "Release",
                    ]
                ),
                "dotnet build",
                cwd=build,
            )
            self.run(["rm", "-rf", target], f"Removing an old {target}")
            self.run(["mv", f"{build}/build/Release", target], "Installing the build")
            for name in ("Robust", "OpenSim"):
                self.install_file(
                    f"{target}/{name}.runtimeconfig.json",
                    self.share(f"runtimeconfig/{name}.runtimeconfig.json"),
                )
            self.run(["rm", "-rf", build, tarball], "Removing build leftovers")
        self.run(
            ["ln", "-sfn", BUILD_NAME, f"{BINARIES_DIR}/master"],
            "Linking Binaries/master",
        )
        self.run(
            ["chown", "-R", f"{OPENSIM_USER}:{OPENSIM_USER}", target], "chown binaries"
        )
        self.run(
            ["chown", "-h", f"{OPENSIM_USER}:{OPENSIM_USER}", f"{BINARIES_DIR}/master"],
            "chown master",
        )

    def step_configs(self):
        values = template_values(self.ga, self.state)
        inst = self.ga.region_instance
        self.install_file(GRIDCONF_PATH, render_gridconf(self.ga, self.state), 0o600)
        for path in sorted((GRID_SHARE / "templates" / "Defaults").glob("*.ini")):
            self.install_file(
                f"{CONFIGS_DIR}/Defaults/{path.name}",
                render_template(path.read_text(encoding="utf-8"), values),
            )
        self.install_file(
            ROBUST_INI, render_template(self.share("templates/Robust.ini"), values)
        )
        for name in ("Robust", "OpenSim"):
            self.install_file(
                f"{CONFIGS_DIR}/{name}.logconfig",
                self.share(f"templates/{name}.logconfig"),
            )
        region_dir = f"{CONFIGS_DIR}/OpenSim/{inst}"
        self.run(
            [
                "install",
                "-d",
                "-o",
                OPENSIM_USER,
                "-g",
                OPENSIM_USER,
                "-m",
                "0755",
                f"{region_dir}/Regions",
            ],
            "Creating the region directory",
        )
        self.install_file(
            f"{region_dir}/local.ini",
            render_template(self.share("templates/region-local.ini"), values),
        )
        self.install_file(
            f"{region_dir}/Regions/Regions.ini",
            render_template(self.share("templates/Regions.ini"), values),
        )

    def step_units(self):
        grid_bin = str(GRID_SHARE / "bin")
        for name in (
            "robust@.service",
            "opensim@.service",
            "robust.target",
            "opensim.target",
        ):
            text = render_template(
                self.share(f"systemd/{name}"), {"GRID_BIN": grid_bin}
            )
            self.install_file(f"{UNIT_DIR}/{name}", text, 0o644, "root")
        self.run(["systemctl", "daemon-reload"], "systemctl daemon-reload")
        self.run(
            ["systemctl", "enable", "robust.target", "opensim.target"],
            "Enabling grid targets",
        )

    def step_firewall(self):
        if not self.ga.firewall:
            self.log("Firewall step skipped (firewall=false).")
            return
        if not self.ok(["systemctl", "is-active", "--quiet", "firewalld.service"]):
            self.log(
                "firewalld is not running; open the Robust and region ports yourself."
            )
            return
        existing = set(
            self.run(
                ["firewall-cmd", "--permanent", "--get-services"], "firewall-cmd"
            ).split()
        )
        zone = (
            self.run(["firewall-cmd", "--get-default-zone"], "firewall-cmd").strip()
            or "public"
        )
        for service, (short, ports) in FIREWALL_SERVICES.items():
            if service not in existing:
                self.run(
                    ["firewall-cmd", "--permanent", f"--new-service={service}"],
                    f"Creating {service}",
                )
                self.run(
                    [
                        "firewall-cmd",
                        "--permanent",
                        f"--service={service}",
                        f"--set-short={short}",
                    ],
                    f"Naming {service}",
                )
                for proto in ("tcp", "udp"):
                    self.run(
                        [
                            "firewall-cmd",
                            "--permanent",
                            f"--service={service}",
                            f"--add-port={ports}/{proto}",
                        ],
                        f"Opening {service}",
                    )
            self.run(
                [
                    "firewall-cmd",
                    "--permanent",
                    f"--zone={zone}",
                    f"--add-service={service}",
                ],
                f"Adding {service} to {zone}",
            )
        self.run(["firewall-cmd", "--reload"], "firewall-cmd --reload")

    def step_robust(self):
        self.run(
            ["systemctl", "enable", "--now", f"robust@{ROBUST_INSTANCE}.service"],
            "Starting Robust",
        )
        url = f"http://127.0.0.1:{self.ga.robust_public_port}/get_grid_info"
        self.wait_for(
            lambda: self.ok(["curl", "-fsS", "-m", "5", "-o", "/dev/null", url]),
            f"Robust did not answer {url} within 3 minutes. Check "
            f"journalctl -u robust@{ROBUST_INSTANCE} and {OPENSIM_HOME}/Log/Robust-{ROBUST_INSTANCE}.log",
            timeout=180,
        )

    def _account_exists(self) -> bool:
        out = self.sql(
            f"SELECT COUNT(*) FROM `{ROBUST_DB}`.UserAccounts "
            f"WHERE PrincipalID = '{self.state['admin_uuid']}';\n",
            "Looking up the admin avatar",
        )
        return out.strip() not in ("", "0")

    def step_admin_avatar(self):
        uuid.UUID(self.state["admin_uuid"])
        if self._account_exists():
            self.log("Admin avatar already exists.")
            return
        ga = self.ga
        screen = [
            "/usr/bin/screen",
            "-S",
            f"Robust-{ROBUST_INSTANCE}",
            "-p",
            "0",
            "-X",
            "stuff",
        ]
        command = (
            f"create user {ga.admin_first} {ga.admin_last} {ga.admin_password} "
            f"{ga.admin_email} {self.state['admin_uuid']}\r"
        )
        self.run(self.as_opensim([*screen, command]), "Sending 'create user' to Robust")
        # Accept the default for the interactive "Model name" prompt.
        self.run(self.as_opensim([*screen, "\r"]), "Answering the model prompt")
        self.wait_for(
            self._account_exists,
            f"The admin avatar {ga.admin_first} {ga.admin_last} did not appear in "
            f"{ROBUST_DB}.UserAccounts. Attach with: sudo -u {OPENSIM_USER} screen -r "
            f"Robust-{ROBUST_INSTANCE}",
            timeout=60,
            interval=3,
        )

    def _region_registered(self) -> bool:
        out = self.sql(
            f"SELECT COUNT(*) FROM `{ROBUST_DB}`.regions WHERE uuid = '{self.state['region_uuid']}';\n",
            "Looking up the region",
        )
        return out.strip() not in ("", "0")

    def step_region(self):
        inst = self.ga.region_instance
        self.run(
            ["systemctl", "enable", "--now", f"opensim@{inst}.service"],
            "Starting the region",
        )
        self.wait_for(
            self._region_registered,
            f"Region '{self.ga.region_name}' did not register with Robust within 5 minutes. "
            f"Check journalctl -u opensim@{inst} and {OPENSIM_HOME}/Log/OpenSim-{inst}.log",
            timeout=300,
            interval=10,
        )

    # -- driver ---------------------------------------------------------------

    def install(self) -> dict:
        self._save_state()
        for step_id in STEP_IDS:
            if step_id in self.state["done"]:
                self.log(f"[grid] {step_id}: already done")
                continue
            self.log(f"[grid] {step_id}...")
            getattr(self, f"step_{step_id}")()
            self.state["done"].append(step_id)
            self._save_state()
        result = {
            "admin_uuid": self.state["admin_uuid"],
            "region_uuid": self.state["region_uuid"],
            "region_screen": self.ga.region_screen,
            "robust_url": f"http://{self.ga.robust_fqdn}:{self.ga.robust_public_port}",
        }
        # Passwords now live only in .gridconf (0600 opensim).
        for key in ("robust_db_password", "region_db_password"):
            self.state.pop(key, None)
        self.state["complete"] = True
        self._save_state()
        return result


def install_grid(ga: GridAnswers, host, log) -> dict:
    """Run (or resume) the managed install. Raises GridInstallError on failure."""
    return _Installer(ga, host, log).install()


def install_state(host) -> dict | None:
    if not host.exists(STATE_PATH):
        return None
    try:
        return json.loads(host.read_text(STATE_PATH))
    except ValueError:
        return None


def grid_answers_dict(ga: GridAnswers, *, redact: bool = True) -> dict:
    data = dataclasses.asdict(ga)
    if redact:
        data["admin_password"] = "***"
    return data
