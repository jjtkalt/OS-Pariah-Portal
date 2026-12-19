# Changelog

All notable changes to OS-Pariah (this web component; formerly “OS Pariah Portal”) are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html) where practical. Release history was migrated from the former `ROADMAP.md` completed sections; future release notes should be appended here.

## [Unreleased]

### Added

- **First-boot setup wizard (issue #25, Slice A):** new root-once `os-pariah-bootstrap` command (`/usr/sbin`, packaged) creates the portal database and a `SELECT`-only account on your existing Robust database, writes `/etc/os-pariah/os-pariah.conf`, patches the nginx vhost (`nginx -t` with rollback), writes a one-time setup token and starts `os-pariah`. Supports `--dry-run`, `--non-interactive --answers FILE` (versioned, strict keys), `--json`, `--force`, and `--new-token`. It never modifies OpenSim.
- **Gated web wizard at `/setup`:** token-unlocked on a fresh install (Super Admin afterwards) for grid identity, Turnstile, SMTP and Matrix/Discord (skippable), and read-only grid file locations. Fresh bootstrap-created installs are redirected to it until the blocking steps are done; existing installs are never gated and fail-open on any error.
- **Versioned setup steps** persisted in the new `setup_state` table (migration `013`, explicit `utf8mb4_unicode_ci`). Later releases can add advisory steps or bump versions; Super Admins see an optional banner, nothing locks.
- **Grid provider interface** with a read-only `external` provider (setting `grid_provider`) and an **instance resolver** (`app/utils/instance.py`, `default` only; other ids reserved). [docs/INSTANCE-ASSUMPTIONS.md](docs/INSTANCE-ASSUMPTIONS.md) records the single-instance assumptions and design rules for future multi-grid and installer work.
- **New-grid mode `os-pariah-bootstrap --mode new`:** installs a complete grid on a virgin openSUSE Leap 16 host before the usual portal bootstrap (folds the OS-Piriah-Installation script into the portal RPM): .NET 8 and MariaDB (`lower_case_table_names=1`, localhost only, empty-server guard), a pinned and SHA256-verified NGC-Tranquillity 0.9.3.9333 build with the IAR no-password patch, the GridTools `/home/opensim` layout and configs, `robust@`/`opensim@` units with the same screen session names, firewalld services, Robust plus a first region, and the admin avatar (its UUID becomes `ADMIN_UUID`). Resumable via `/var/lib/os-pariah/grid-install.json`; refused when any grid is already present. Existing mode is unchanged and remains the default.
- Answers files are now `answers_version: 2` (adds `mode` and `grid`); version 1 files are still read as existing mode.
- **`managed` grid provider** with a read-only *Grid running* wizard step, and `/etc/os-pariah/seed-settings.json`, applied once by `migrate.py` (never overwriting stored values) so a managed install starts with matching grid identity, Robust ports and `IAR_REGION_SCREEN`.
- New setting `gatekeeper_log_dir` (default `/home/opensim/Log`) used by the gatekeeper log worker instead of a hard-coded path.
- CI: the `migrate` job now runs migrations twice and verifies the seeded `setup_state`.

### Changed

- Docs: [DEPLOYMENT.md](docs/DEPLOYMENT.md) leads with the Quick start (install RPM, `os-pariah-bootstrap`, `/setup`); the manual steps remain as the equivalent reference. [OPERATIONS.md](docs/OPERATIONS.md) gains *Setup steps*; ROADMAP and PHILOSOPHY updated.
- RPM `%post` message points to `os-pariah-bootstrap` (both modes); the RPM ships `packaging/grid/` (templates, units, run script) without installing any OpenSim unit itself.

## [1.2.5] – 2026-12-02

Hotfix over **v1.2.4**: portal backup ownership for opensim offsite copy, plus Super Admin update-check / verified in-app RPM apply. Upgrade from v1.2.4 is a straight RPM install; no migrations are required. After upgrade, repair any existing root-owned backup trees once (see Fixed).

### Added

- **Super Admin update check:** compares the installed portal version to the latest public GitHub Release (cached, fail-open) and shows a banner plus a System Settings status for Super Admins.
- **Verified in-app RPM apply (Super Admin):** System Settings can start `os-pariah-apply-update.service` via a narrow sudoers grant. The root oneshot downloads the RPM and `.sha256`, requires SHA256 match and `rpm --checksig` GPG OK (and `geteuid()==0`), then `rpm -Uvh` + `systemctl restart os-pariah`. Migrations still run on `ExecStartPre`. Aborts with a Super Admin–visible status reason on any assurance failure.

### Fixed

- **Portal backups owned root:root / unreadable by opensim:** `os-pariah-backup.service` now runs as `User=os-pariah` `Group=opensim`, so each run is created with the shared ownership the offsite copy job expects. Backup copies are `0750` / `0640` (group-readable); live `/etc/os-pariah/secrets` stays `0600`. The only remaining root step is IAR timer drop-in sync via `ExecStart=+/…/sync_iar_timer.py`. After upgrading, repair any existing root-owned trees once: `sudo chown -R os-pariah:opensim /home/opensim/Backups/portal && sudo chmod -R u=rwX,g=rX,o= /home/opensim/Backups/portal && sudo find /home/opensim/Backups/portal -type f -exec chmod 0640 {} +`.

## [1.2.4] – 2026-11-26

Hotfix over **v1.2.3**: the in-viewer welcome page now follows the grid's theme settings. Upgrade from v1.2.3 is a straight RPM install; no migrations or config changes are required.

### Fixed

- **Viewer splash ignored the grid theme:** `/comms/splash` linked `base.css` directly and never set the background image, so `custom_css_path` and `portal_background_image` had no effect there. Favicon, stylesheet, and background variable now come from a shared `_head_theme.html` partial that both `base.html` and the splash include.

### Changed

- **Splash/news styling uses theme tokens and base components:** splash frame is `<div class="main splash-screen">` (reuses `.main`; centered at the same width as other pages), headings use `.card-header`, stat boxes use `--info-bg` instead of a hard-coded color, and the duplicated inline alert/accent styles on splash and the news feed are replaced by `.group--accent` / `.group--danger`. Removed dead `max-height` and undefined utility classes.
- **Docs:** new *Theming (custom CSS)* section in [docs/OPERATIONS.md](docs/OPERATIONS.md) with theme-author and template-author rules; manual Theming note updated.

### Known issues

- None recorded. Track new findings as GitHub issues or append here before tagging a release.

---

## [1.2.3] – 2026-11-23

Patch over **v1.2.2**: calendar collation fix, fuller portal self-backups, and cleaner release RPM assets.

### Fixed

- **MariaDB collation mix on calendar pages:** migration `012_unify_utf8mb4_collation.sql` converts the portal DB and all tables to `utf8mb4_unicode_ci`, fixing `Illegal mix of collations (utf8mb4_uca1400_ai_ci … utf8mb4_general_ci)` on `/events/` and `/events/moderation` (JOIN of calendar tables to `region_configs`). Connection pools and `migrate.py` set `charset=utf8mb4`.
- **Portal backup nginx path:** self-backup copies `/etc/nginx/vhosts.d/os-pariah.conf` (post-rename), not the old `OS-Pariah.conf` name.

### Changed

- **Portal self-backup:** backup directory owned `os-pariah:opensim` `0750`; each run also archives `/etc/os-pariah/*` and `/var/lib/os-pariah/uploads` (ticket attachments). Still excludes texture cache, logs, and IAR download trees.
- **Release RPM assets:** disable empty `debugsource` generation (`%global debug_package %{nil}`) and attach/sign only `os-pariah-[0-9]*.rpm` so GitHub Releases no longer publish a useless ~6 KB debugsource package. Each release also attaches a `*.rpm.sha256` checksum (computed after GPG signing) for download verification.

### Known issues

- None recorded.

---

## [1.2.2] – 2026-11-22

Patch hotfix over **v1.2.0** / withdrawn **v1.2.1**: RPM install now declares `Provides` for `user(os-pariah)`, `group(os-pariah)`, and `group(opensim)` so zypper can resolve auto-`Requires(pre)` from `%attr` ownership. Prefer this tag for the signed package.

### Fixed

- **RPM install:** `nothing provides 'group(opensim)'` — add `Requires(pre): shadow` and `Provides` for the accounts created in `%pre`; keep idempotent `groupadd`/`useradd` so `%post` chown works when OpenSim is not pre-provisioned.

### Known issues

- None recorded.

---

## [1.2.1] – 2026-11-20

> **WITHDRAWN — do not install.** GitHub release artifacts and tag removed. The published RPM failed install on hosts without a pre-existing `opensim` group (`nothing provides 'group(opensim)'`). Use **v1.2.2**.

Patch re-release of **v1.2.0**: same application/product content; only GitHub release automation was updated so the signed openSUSE RPM could build and attach. Superseded by the packaging Provides fix in 1.2.2.

### Fixed

- **Release RPM workflow:** move “commit must be on `main`” into host `ci-gate` (GitHub compare API); `build-rpm` Leap container is packaging-only. Avoids git exit 128 from dubious ownership on the bind-mounted workspace (a side effect of running ancestry checks inside the Leap job after security/assurance hardening). Documented in [docs/OPERATIONS.md](docs/OPERATIONS.md) § Releasing.

### Known issues

- Install fails without a pre-existing `opensim` group (fixed in 1.2.2).

---

## [1.2.0] – 2026-11-20

Minor release with a **breaking rename** to the `os-pariah` slug and a focused security/hardening pass. Operators on v1.1.x must reinstall against the new paths/units (no in-place path migration).

### Breaking

- **Rename to the `os-pariah` slug** ([docs/NAMING.md](docs/NAMING.md)): product name **OS-Pariah**; RPM `os-pariah` (was `os-pariah-portal`); install root `/opt/os-pariah`, config `/etc/os-pariah`, runtime `/run/os-pariah` (socket `os-pariah.sock`), logs `/var/log/os-pariah`; Linux user/group `os-pariah` (was `pariah`); master unit `os-pariah.service` with `os-pariah-worker-{iar,log,calendar}`, `os-pariah-cloudflare-ip`, `os-pariah-backup` (was `pariah*`); sudoers `/etc/sudoers.d/os-pariah-worker`; nginx `os-pariah.conf` / `os-pariah-cloudflare-ip.conf`; texture cache `/home/opensim/FSAssets/os-pariah-cache`. Database name stays `os_pariah`; env vars are `OS_PARIAH_DB_*`. Enable only `os-pariah.service`. No in-place migration from v1.x paths/units is provided (zero installed base during QA).
- **Private ticket uploads:** attachments move to `/var/lib/os-pariah/uploads/tickets` (`0750`), served only through authenticated routes (not `app/static/uploads`).
- `docs/ARCHITECTURE-EXCEPTIONS.md` removed; replaced by `docs/NAMING.md` (naming + `ADMIN_UUID` exception) and `docs/ROADMAP.md`.

### Security

- **CSP / headers:** Content-Security-Policy (`object-src 'none'`, Turnstile allowlist) plus `Permissions-Policy`, `Referrer-Policy`, and HSTS `max-age=31536000; includeSubDomains` on the packaged vhost; Flask sends the same CSP/frame/nosniff/permissions/referrer headers as a non-nginx fallback.
- **Session refresh:** session permissions and `userLevel` are re-synced from the databases on every request, so bans and role/level changes take effect without waiting for cookie expiry.
- **Supply chain:** `requirements.txt` is hash-pinned (`pip-compile --generate-hashes`) and installed with `--require-hashes`.
- **RBAC:** role form accepts only known single-bit permissions (blocks composite values that previously minted Super Admin); `set_level` is Super-Admin-only with range checks; login bootstrap grants Super Admin only for configured `ADMIN_UUID` (not bare `userLevel >= 250`).
- **CSRF:** Flask-WTF `CSRFProtect` enabled globally (API bot + OIDC token exempt); logout is POST; templates inject CSRF meta/token.
- **Host-header:** `ProxyFix` no longer trusts `X-Forwarded-Host`/`Prefix`; emailed/OIDC absolute URLs use configured `portal_url`.
- **XSS / IDOR:** approvals and settings admin JS use `data-*` attributes; ticket replies require owner or staff.
- **OIDC:** requires registered `oidc_clients` row, exact redirect URI, and client secret; signing key prefers `/etc/os-pariah/oidc_private.pem`.
- **Secrets / captcha:** production refuses insecure default `SECRET_KEY`; Turnstile defaults are empty (fail closed until configured); audit log uses its own DB connection (no mid-request commit).
- **`migrate.py`:** exits non-zero on failure; resolves `migrations/` from repo root.
- **Packaging:** `/opt/os-pariah` (code, scripts, venv) is now `root:root` with `go-w`; only upload/runtime dirs stay `os-pariah`-owned. `opensim` group is created in `%pre` if missing; sudoers drop-in is `0440 root:root`; `sudo` and `screen` are RPM `Requires:`.
- **sudoers:** the `os-pariah` user may only `systemctl start os-pariah-worker-iar.service` (stop/restart removed).
- **Release workflow:** RPM builds are gated on a successful *Automated Tests* run for the release SHA; `softprops/action-gh-release` is pinned by commit; tag/run values are passed via `env`.
- **Nginx:** removed duplicate `include` of the Cloudflare real-IP conf; security headers repeated in nested locations (`always`); `limit_req_status 429`; client-supplied `X-Forwarded-Host` / `X-Forwarded-Prefix` cleared.
- **`SECURITY.md`:** reports go through GitHub Private Vulnerability Reporting; supported versions = latest release on `main`.

### Changed

- **systemd:** `os-pariah.service` uses `Wants=` for the IAR worker (timers stay `Requires=`); `sync_requirements.py` runs as root via `ExecStartPre=+`. `os-pariah-worker-iar.service` no longer `Requires=os-pariah.service`.
- **Calendar:** `os-pariah-worker-calendar.timer` now fires every **1 minute**; start/halfway/reminder windows in `scripts/calendar_notifications.py` are late-tolerant (90 s / 90 s / 60 s) and rely on `notification_already_sent` for dedup.
- **Firewall sync:** `scripts/sync_firewall.py` diffs against `firewall-cmd --permanent --direct --get-all-rules`, removing Host-ID DROP rules for hosts no longer banned and only adding missing rules.
- **Backup:** IAR timer drop-in now resets `OnUnitActiveSec=` before setting the configured interval.
- **Pre-commit:** only Ruff runs on commit; the full `check-local` gate runs on `pre-push`.
- **requirements.txt:** test-only packages and unused `dicttoxml` / `Pygments` removed; added `Flask-WTF`. Dependabot + follow-up pins including `icalendar` 7.3.2 and `ruff` 0.17.6 (CI / pre-commit aligned).

### Added

- Branded static error pages (`app/static/errors/`), `app/error_handlers.py` + `templates/errors/*`, static `app/static/manual.html` served by nginx at `/manual.html`.
- `Makefile` (`lint`, `fmt`, `test`, `check`, `audit`, `sync`, `lock`), `tests/test_packaging_units.py`, `docs/NAMING.md`, `docs/ROADMAP.md`, OIDC notes in `docs/OPERATIONS.md`.
- Dependabot tracks GitHub Actions.
- Regression tests for composite RBAC bits, `set_level` gate, and ticket reply IDOR.

### Known issues

- None recorded.

---

## [1.1.1] – 2026-11-20

Patch release: dependency security updates, portal self-backup / IAR sweep timers, and CI/release workflow hardening for the `develop`/`main` branch model.

### Added

- **Portal self-backup:** `pariah-backup.service` / `.timer` runs `scripts/backup_portal.py` daily (03:30) to dump the Pariah MariaDB database and copy significant files (`/etc/os_pariah/os-pariah.conf`, `secrets`, nginx vhost, Cloudflare real-IP conf) under `portal_backup_dir` (default `/home/opensim/Backups/portal`), with `portal_backup_retention_days` (default 14). Cache and user IAR download trees are excluded.
- **IAR sweep timer:** `pariah-worker-iar.timer` periodically starts the same `worker.py iar` entrypoint used for on-demand IAR creation (pending catch-up + retention cleanup). Interval defaults to **7 days** via `iar_sweep_interval_days`; the backup job writes a systemd drop-in so the timer tracks that setting.
- Worker cleanup tests covering IAR retention SQL/file removal and texture cache age keep/clear behavior.
- **CI:** `delete-merged-branch.yml` removes merged feature branches while protecting `main` and `develop`. Pull-request CI now runs for both `main` and `develop`. RPM builds refuse releases whose commit is not on `main`.

### Changed

- Dynamic config resolution treats **DB override → `KNOWN_SETTINGS` schema default → call-site default** as authority in both `app.utils.db.get_dynamic_config` and `scripts/worker.py` (call-site defaults no longer shadow schema). Worker retention helpers use `get_dynamic_config_int` for `iar_retention_days` and `texture_cache_retention_days`.
- Dependency security and maintenance bumps (Dependabot + `pip-audit` track), including `certifi` 2026.10.23, `cryptography` 50.0.2, `gunicorn` 27.0.1, `numpy` 2.5.5, `PyJWT` 2.15.1, `urllib3` 2.8.0, `Werkzeug` 3.1.9, and related transitive pins.
- Ruff pinned to **0.17.5** across CI, pre-commit, and `requirements-dev.txt`.

### Known issues

- None recorded.

---

## [1.1.0] – 2026-09-15

Minor release: Python **3.13** runtime, packaging ownership hotfixes (#61), texture gallery performance, and ops/docs polish. Prefer this over withdrawn **v1.0.1**. Operators still on **v1.0.0** should upgrade here (not via 1.0.1).

### Fixed

- **Texture gallery hang:** global listing no longer drives from a full `inventoryitems` ⨝ `fsassets` join on the request path. Recent rows are served from Pariah `texture_gallery_snapshot` (refreshed by `pariah-worker-log`: at least the last **14 days**, topped up to at least **2000** rows on quiet grids, capped for busy grids); Robust queries use an fsassets-first plan. Optional additive Robust indexes via `scripts/apply_robust_texture_indexes.py` (see #59).
- **`/etc/os_pariah` directory ownership:** restore group `opensim` (`0750 pariah:opensim`) so worker units (`User=opensim`) can read `os-pariah.conf`. v1.0.1 incorrectly used `pariah:pariah`, which made workers fall back to default `pariah_user` and fail MariaDB auth (#61). Secrets remain `0600` / `pariah`-only.
- **Texture cache directory ownership:** `/home/opensim/FSAssets/pariahcache/` is `0775 pariah:opensim` so the portal can write JPGs and `opensim` workers can run cache cleanup (#61).

### Added

- **Local CI gate:** `scripts/check_local.py` runs Ruff lint/format check, pytest, and `pip-audit` (wired as a pre-commit hook; see Contributing in `README.md`). Ruff is pinned to **0.16.1** across CI, pre-commit, and `requirements-dev.txt`.
- Migration `011_texture_gallery_snapshot.sql` and settings `texture_gallery_snapshot_days` (default 14), `texture_gallery_snapshot_min_rows` (default 2000), `texture_gallery_snapshot_limit` (max-row safety cap).
- Ops one-off: `scripts/apply_robust_texture_indexes.py` + `scripts/sql/robust_texture_gallery_indexes.sql`.
- **Portal favicon:** default `app/static/images/pariah.ico` linked from `base.html`, splash, and the user manual; override via System Settings → Grid Identity → `portal_favicon`. `/favicon.ico` redirects to the configured icon for clients that probe the site root (nginx now proxies that path instead of swallowing it).
- **Dependabot:** group all pip dependency updates into a single monthly PR (`groups.all-dependencies` with `patterns: ["*"]`).
- Deployment notes for providing Python 3.13 on **Leap 15.6** (no stock 3.13) versus Leap 16 OSS packages.

### Changed

- **Python 3.13:** runtime target bumped from 3.12 (CI, Ruff `target-version = "py313"`, deployment docs). Aligns with Platform Standards and openSUSE Leap 16. RPM requires `/usr/bin/python3.13` (recommends `python313` / `python313-devel`); `%post` uses `python3.13 -m venv --clear` so upgrades recreate the venv cleanly. `%pre` fails early with install hints when 3.13 is missing.
- **Registration password rationale** documented under Portal → Registration Page in `PHILOSOPHY.md` (createuser immediately, park at `UserLevel -1`, never store plaintext in Pariah).

### Removed

- **`DesignProcess.md`:** retired design-era draft (~3.5k lines of stale code snapshots). Living docs are `PHILOSOPHY.md`, `docs/DEPLOYMENT.md`, `docs/OPERATIONS.md`, and the codebase.

---

## [1.0.1] – 2026-07-20

> **WITHDRAWN — do not install.** GitHub release artifacts removed. Packaging regression: `/etc/os_pariah` was owned `pariah:pariah` mode `0750`, so `opensim` workers could not read the config and failed with `Access denied for user 'pariah_user'@'localhost'`. Stay on **v1.0.0** or apply the workaround in [#61](https://github.com/jjtkalt/OS-Pariah-Portal/issues/61) until **v1.1.0**.

Maintenance release focused on dependency security updates and Platform Standards alignment. Changes since [1.0.0](#100--2026-05-31).

### Security

- **Dependency updates** addressing current advisories and supply-chain freshness: `cryptography` 46.0.7 → 49.0.0, `PyJWT` 2.12.0 → 2.13.0, plus `certifi`, `bleach`, and related transitive pins.
- **Secrets separation (ADR-013):** `SECRET_KEY` is generated and stored in `/etc/os_pariah/secrets` (mode 0600, owned by `pariah`), not in the main config file; development uses a project-root `.secrets` fallback via `scripts/ensure_secrets.py`.
- **Cloudflare client IP trust:** packaged `pariah-cloudflare-ip` timer/service keeps nginx `set_real_ip_from` ranges current so access control and audit logs see true client addresses behind Cloudflare Full (strict).

### Added

- Daily Cloudflare IP range updater (`scripts/update_cloudflare_real_ip.py`, `pariah-cloudflare-ip.service` / `.timer`), pulled in by the master `pariah.service`.
- Dependabot configuration for pip dependency PRs.
- Ruff lint and format with pre-commit hooks and a CI `lint` job.
- Platform Standards packaging and docs depth: tabbed `/manual.html`, `app/static/css/base.css` tokens, `docs/DEPLOYMENT.md`, and `docs/OPERATIONS.md`.

### Changed

- Align portal install layout with Platform Standards (secrets path, CSS rename `central.css` → `base.css` with migration `010_rename_central_css.sql`, Cloudflare conf naming).
- Admin template markup cleanup for consistency with shared form styling.

### Dependencies

- Bumped: `cachelib`, `certifi`, `charset-normalizer`, `cryptography`, `DBUtils`, `Flask-Caching`, `packaging`, `PyJWT`, `PyMySQL`, `pytest`, `markdown`, `bleach`.

---

## [1.0.0] – 2026-05-31

First stable release. Changes since [0.10.1](#0101).

### Added

- **Calendar and events:** month/week/schedule views, recurring events, community suggestions with staff moderation, follows with email and in-world reminders, iCal/RSS subscription feeds, and tier/category filtering.
- **Grid Service Bot integration:** in-world group chat and notice delivery for event announcements; admin bot message queue with retry; packaged LSL scripts and `pariah-worker-calendar` timer/service.
- **Online users page** (`/comms/online`): portal view of who is online, respecting RBAC for all-regions vs public-only visibility (shared logic with the online HUD).
- **Registration application notes:** pending registration details are persisted to staff user notes in the same transaction as the application.
- **`sync_requirements.py`:** pre-start dependency sync invoked from `pariah.service` so RPM installs stay aligned with `requirements.txt`.

### Security

- Texture proxy and IAR download routes validate normalized paths against their base directories to block path traversal (CodeQL findings).

### Changed

- Role management audit log entries include human-readable RBAC labels before and after permission changes.
- GitHub Actions workflows use refined `permissions` scopes.

### Dependencies

- `idna` updated (Dependabot maintenance track).
- New calendar dependencies: `python-dateutil`, `icalendar`.

---

## [0.10.1] – 2026-05-12

Changes since [0.10.0](#0100).

### Security

- Manage Roles: restrict changing your own permission mask unless you are already Super Admin; reserve destructive capabilities (e.g. purge assets, delete grid users, assign Super Admin) for Super Admins, not only for users who hold manage-roles.
- Gatekeeper lookup: add `PERM_VIEW_PPI` so PPI (IP, MAC, HostID) is not exposed to everyone with user lookup.
- Separate Knowledge Base document editing from grid policy editing permissions.

### Fixed

- Gatekeeper lookup showed “Unknown User” for some hypergrid paths after Robust enrichment; linkage of IP/MAC/HostID to names and UUIDs restored (includes HG lookup hotfix).
- Password reset via token could fail internally; expired or superseded tokens are cleaned up more reliably.
- Registration “Required Reading” listed non-policy documents; only binding policies that do not require login are shown.
- Manage Regions: permission checks now use `check_bit` consistently.
- RBAC when all portal bits are removed from a user; redundant RBAC checks skipped for in-world admin Robust tiers (0, 200) per policy.
- Online HUD no longer relies on legacy `is_admin` / userlevel checks alone; visibility follows RBAC (including region-owner scenarios).
- **Policy agreement:** agreeing to an updated policy version **only** restores Robust user level from the policy-decline lock tier. Staff and admins (normal positive levels) are no longer reset to 0/1 when recording agreement.
- **Texture gallery worker:** cache cleanup uses configurable retention again (see Added); fixes unintended aggressive deletion when retention was hard-coded shorter than documented defaults.

### Added

- Policy decline flow: configurable Robust lock tier (`policy_decline_user_level`); users can still log in to read policies and agree or decline.
- Who may see which regions on the online HUD respects region config (e.g. public listing toggle), not legacy listable-region settings.
- Configurable portal background image via settings (theming without editing packaged CSS).
- **Settings schema:** `selectable` field type with comma-separated `options`; validated on save (e.g. **Region Owner/Estate Manager Controls** as a dropdown: `no` / `owners` / `owners_managers`).
- **`texture_cache_retention_days`** setting (default 30); `scripts/worker.py` cleanup honors it for JPG cache files under `texture_cache_path`.
- Ban creation collects associated account identifiers and notes for review and escalation.
- Portal version string shown in the UI (`app/version.py`; RPM-friendly).
- Region owners / estate managers (optional): start/stop/restart and HUD visibility via region-control permission, without full region management—tiered by `region_owner_control_level`.
- Robust **systemd unit name** setting for optional service restart after MAC ban sync.
- This changelog as the canonical release history; legacy roadmap retired (planned work tracked in GitHub issues).

### Changed

- Gatekeeper lookup: named results sorted; “Valid Region Host IPs” replaced by Region DNS mappings with warnings when a region hostname has no mapping.
- Regions list UI: clearer enabled/disabled presentation.
- Policy admin: minor/major bump preview shows the resulting version strings accurately.
- Grid connectivity settings clarified further (`domainName`, Robust host/ports/protocol, derived public/private URLs).
- Ban management UI and Gatekeeper-oriented display names on bans.
- User management and helpdesk ticket handling refactored to reduce inappropriate reliance on raw IP fields where Robust identifies users.

### Dependencies

- `urllib3` updated (Dependabot security/maintenance track).

---

## [0.10.0]

_range approximates roadmap “Completed (v0.9.4 – v0.10.0)”._

### Added

- Role-based access control (RBAC): assign portal permissions to non-grid-admin users via dedicated UI; extensible for future permissions.
- Bootstrap path for grid owners: users at userlevel 250+ with no RBAC row receive Super Admin until RBAC is assigned (recovery / first admin).
- Profile page shows current email; admins can change user email and issue forced password resets.
- Audit trail in the database for portal changes, with review UI for high admins.
- Settings: “no reset to default” settings; per-field auto-save with inline success/error instead of a global “Save All”; clearer default vs overridden indicators.

### Changed

- Clarify and split grid connectivity settings (`domainName`, robust host/ports, protocols, derived public/private Robust URLs) instead of overloading `DOMAIN`.

---

## [0.9.4]

_range approximates roadmap “Completed (v0.9.2 – v0.9.4)”._

### Security

- Dependency updates for known vulnerabilities.
- Tighter sudoers layout via dedicated `pariah_workers` include instead of inline spec echoes.

### Fixed

- `check_mariadb.py` missing from RPM install.
- Migration: `region_configs.is_active` column.
- Config file group ownership so OpenSim can run worker services.
- Systemd unit path for RPM (`/usr/lib/systemd/system/`).
- Policy bouncer firing when no policies exist; default `global_policy_version` semantics.
- Splash/policy handling when global policy version is unset.
- Region controls: sudo failures after permission tightening.
- CSS path theming overwritten on upgrade (configurable location).
- Change-email flow database error.
- Hypergrid users incorrectly offered user level changes in lookup.
- User password change reported success when Robust update failed; URL/config/method corrected.
- IAR generation failure (`NoneType` path).
- Variable label/description fixes (`allow_ticket_deletion`, `region_host_ips`).
- Settings save wrote defaults into DB; only persist overrides and show default values clearly.

### Added

- Splash/welcome screen content for viewers.
- Helpdesk: filter closed/withdrawn tickets.
- Texture/photo review for admins; texture gallery improvements (orphan handling, search by name, skip non-display types, hash UX).
- Region configurations: disable/re-enable/delete workflow.
- Gatekeeper cross-reference: multi-match buttons for exact search; grid-from info on UUIDs; display last-seen timestamps.
- User display name changes for admins.
- `%license` in spec; assorted packaging fixes.

### Changed

- Main content width/CSS centralization sweep.
- Gatekeeper cross-reference and listing behaviors.

---

## [0.9.2]

_range approximates roadmap “Completed (v0.9.0 – v0.9.2)”._

### Added

- RPM packaging pipeline for openSUSE/RHEL.
- Unix socket deployment for Gunicorn.
- GitHub Actions for CI and releases.
- Database migration engine (`migrate.py`).
- Webhook/settings UI improvements (discoverable variables, grouped blocks).
- Expanded testing direction (integration/smoke coverage).

### Fixed

- Registration form regression (submit affordance messaging).
- Helpdesk layout (half-width submit, ticket view height).
- Grid branding link targets home/base URL correctly.

### Changed

- Default values pulled from migrations vs hard-coded defaults where appropriate.
- Bans/warnings behavior verified against firewall and Robust.

---

## Earlier history

Items from roadmap “v0.9.0 – v0.9.2” also referenced foundational verification (bans, user promotion, etc.). For detail prior to this changelog, see git history and archived roadmap commits.
