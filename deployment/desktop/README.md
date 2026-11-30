# PeaOps desktop launcher (hidden console)

Starts the Dockerized stack in the background and opens the UI only after the
health endpoint responds. No command prompt/terminal window is shown.

## URLs and ports

| Platform / mode | UI URL | Source |
|---|---|---|
| Windows production (install.ps1) | `http://127.0.0.1:8080/` | `HTTP_PORT=8080`, `HTTPS_PORT=8443` in `deployment/server/.env.production` |
| Windows local demo (`PEAOPS_DEMO=1`) | `http://127.0.0.1:8090/` | `docker-compose.local.yml` demo proxy |
| Linux production (install.sh) | `https://127.0.0.1/` | `HTTP_PORT=80`, `HTTPS_PORT=443` (self-signed cert warning expected) |
| Linux/local demo (`PEAOPS_DEMO=1`) | `http://127.0.0.1:8090/` | demo proxy |

Override with `PEAOPS_URL` before installing/running the launcher. Launchers use
`.env.production` (falling back to a legacy `.env`) for Compose settings.

## Windows

```powershell
powershell -ExecutionPolicy Bypass -File deployment\desktop\install-desktop-launcher.ps1
```

Creates a Desktop **PeaOps** shortcut and a Start Menu **PeaOps** folder with
**Start PeaOps** and **Stop PeaOps**. The user variable `PEAOPS_URL` defaults to
`http://127.0.0.1:8080/`. Double-clicking **PeaOps** runs `PeaOps.vbs`, which
starts `peaops-start.cmd` with window style `0` (hidden, non-blocking), polls
`/api/v1/health/ready` for up to 60 seconds, then opens the browser. All output
is appended to `deployment/desktop/peaops-launcher.log`. Docker Desktop must be
running.

To uninstall the shortcuts (Docker data is kept):

```powershell
powershell -ExecutionPolicy Bypass -File deployment\desktop\uninstall-desktop-launcher.ps1
```

## Linux

```bash
bash deployment/desktop/install-desktop-launcher.sh
```

Installs two entries with `Terminal=false`: **PeaOps ERP** (start) and
**Stop PeaOps ERP** (stop). The start entry runs `peaops-launch.sh` via `nohup`,
waits for health, then calls `xdg-open`. Output goes to `peaops-launcher.log`.

For the plain-HTTP demo proxy:

```bash
PEAOPS_DEMO=1 PEAOPS_URL=http://127.0.0.1:8090/ bash deployment/desktop/install-desktop-launcher.sh
```

To uninstall the desktop entries:

```bash
bash deployment/desktop/uninstall-desktop-launcher.sh
```

## Notes

- The launcher never keeps a visible terminal; if startup or the health wait
  fails, inspect `deployment/desktop/peaops-launcher.log`.
- HTTPS UI on Windows is `https://127.0.0.1:8443/` (self-signed certificate
  requires accepting the browser warning).
- `*.log` is git-ignored; logs stay local.
