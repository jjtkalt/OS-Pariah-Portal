# OS-Pariah Compatibility Matrix

OS-Pariah (this web component) is fundamentally an enterprise-grade web interface for OpenSimulator databases and RPC endpoints. Because of this tight integration, OS-Pariah is sensitive to upstream database schema changes.

Our primary development target and officially supported branch is **NGC-Tranquility** and using the **OS-Pariah Installation** project, as it aligns with the enterprise best practices OS-Pariah is built upon.

While OS-Pariah *may* work with standard OpenSimulator Core or other forks, we do not officially guarantee support or write custom database fallback queries for them. If a version is listed as compatible below, it means it has been tested and verified to work.  We may also add information about various efforts to patch for other versions if we are made aware of them and they continue to provide the level of functionality and stability that we are striving for.

## 📊 Supported Versions

| OS-Pariah | NGC-Tranquility | Status | Notes |
| :--- | :--- | :--- | :--- |
| **v1.2.5** | 🟢`v0.9.3.9333` | 🟢Active | Current supported stable release. Hotfix: portal backups run as `os-pariah:opensim` (opensim-readable); Super Admin update-check and verified in-app RPM apply. Prefer Leap 16 (`python313`); Leap 15.6 needs a local 3.13 — see `docs/DEPLOYMENT.md`. |
| **v1.2.4** | 🟢`v0.9.3.9333` | 🟡Superseded | Prefer v1.2.5. Hotfix: viewer splash (`/comms/splash`) follows the configured custom CSS, background image, and favicon. |
| **v1.2.3** | 🟢`v0.9.3.9333` | 🟡Superseded | Prefer v1.2.5. Collation fix for `/events`; portal backups include uploads + `os-pariah:opensim` ownership; release RPM ships SHA256 and no debugsource. |
| **v1.2.2** | 🟢`v0.9.3.9333` | 🟡Superseded | Prefer v1.2.5. Same product as v1.2.0 plus RPM `Provides` for `group(opensim)` / os-pariah accounts (fixes zypper install). |
| **v1.2.1** | 🟢`v0.9.3.9333` | 🔴Withdrawn | **Do not install.** Release/tag removed. RPM lacked `Provides: group(opensim)`, so install failed on hosts without that group. Use v1.2.5. |
| **v1.2.0** | 🟢`v0.9.3.9333` | 🟡Superseded | Prefer v1.2.5. Breaking `os-pariah` rename; security hardening. |
| **v1.1.1** | 🟢`v0.9.3.9333` | 🟡Superseded | Previous stable; upgrade to v1.2.5 recommended (new install paths). Dependency security updates; portal self-backup and IAR sweep timers; CI/release hardening. |
| **v1.1.0** | 🟢`v0.9.3.9333` | 🟡Superseded | Previous stable; upgrade to v1.2.5 recommended. Python 3.13 runtime; #61 ownership hotfixes; texture gallery snapshot. |
| **v1.0.1** | 🟢`v0.9.3.9333` | 🔴Withdrawn | **Do not install.** Packaging (old paths: `/etc/os_pariah`, user `pariah`) set the config dir to `pariah:pariah` `0750`, so `opensim` workers cannot read conf (see #61). Upgrade to v1.2.3, or apply the ownership workaround on v1.0.0. |
| **v1.0.0** | 🟢`v0.9.3.9333` | 🟡Superseded | Previous stable; upgrade to v1.2.5 recommended. |
| **v0.10.1** | 🟢`v0.9.3.9333` | 🟡Beta | Beta release (not tagged; see v1.0.0). |
| **v0.10.0** | 🟢`v0.9.3.9333` | 🟡Beta | Beta Release. |
| **v0.9.4** | 🟢`v0.9.3.9333` | 🟡Beta | Beta Release. |
| **v0.9.3** | 🔴 | 🔴 Abandoned | Critically failed release testing, dropped. |
| **v0.9.2** | 🟢`v0.9.3.9333` | 🟡Beta | Beta Release. |
| **v0.9.0 - v0.9.1** | 🟡`v0.9.3.9333`<br />⚪`v0.9.3.9254` | 🟡Beta | Initial post-alpha Release. |
| **v0.x.x** | 🔴Pre-Tranquility | 🔴Legacy | Alpha source - Testing and POC releases. |

Legend: 🟢Supported, 🟡Partially functional, ⚪Untested but should be fully to partially functional, 🔴Not Functional

## 🔍 How Compatibility is Determined
OS-Pariah relies on specific structures within the `robust` database (EG: the `useraccounts`, `griduser`, or `auth` tables) as well as standard Gatekeeper logging formats. 

If an upstream OpenSimulator update alters these database schemas or removes required XML-RPC endpoints, compatibility will break. We will update this matrix as we test new upstream releases.

## 🛠️ Using Unsupported Versions
If you are running a grid on an unlisted or unsupported version of OpenSimulator (such as an older Core fork), OS-Pariah may still install correctly, but you may experience issues like, but not limited to:
* 500 Server Errors during login or registration.
* Missing functions integrated.
* Incorrect function access.
* Failed configuration coordination.
* Failures in the background IAR backup worker.
* Inaccurate online user counts.

If you successfully run OS-Pariah on an unlisted version, please open an Issue on GitHub so we can update this matrix!
