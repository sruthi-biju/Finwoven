# Local setup runbook (Windows 10/11, PowerShell)

Synthetic data only. Everything runs natively (ADR-014): two Windows services (PostgreSQL 18.7,
Neo4j Community 2026.10.2) plus two Python processes (API, worker). Ubuntu 24.04 uses
`scripts/linux/*.sh` with the same `dev.py` commands.

## Minimums

8 GB RAM (16 recommended), 4 logical cores, 10 GB free disk, x64 Windows. Windows on ARM is not
supported yet (ADR-027). `dev.py doctor` checks all of this.

## Before you start

- Use **PowerShell**, not Command Prompt. In PowerShell the prompt starts with `PS C:\...`.
  Running a `.ps1` file from Command Prompt opens it in a text editor instead of running it.
- Put the repository **outside OneDrive** (and other synced folders such as Dropbox), for
  example `C:\dev\Finwoven` or `D:\projects\Finwoven`. Setup creates tens of thousands of files
  (`backend\.venv`, `apps\web\node_modules`) that sync tools lock and slow down.

## 0. Get the code (once)

You need Git. If `git --version` fails, install it: `winget install --exact --id Git.Git`, then open
a new PowerShell window.

```powershell
New-Item -ItemType Directory -Force C:\dev | Out-Null
cd C:\dev
git clone https://github.com/sruthi-biju/Finwoven.git
cd Finwoven
```

## 1. Allow local scripts for your user (once)

```powershell
Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
```

## 2. Install tools and services (once per device, PowerShell as Administrator)

Start menu, type PowerShell, right-click **Windows PowerShell**, choose **Run as administrator**,
`cd` to the Finwoven folder, then:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\windows\install.ps1
```

Expected, harmless messages: uv's "Failed to hardlink files; falling back to full copy" when
the repository is on a different drive from your user folder, and "Waiting for service ... to
start" near the end. Close this window when it prints `Done`.

What it does, in order (each step is skipped if already done, so re-running is safe):

1. uv 0.13.13 and Python 3.14, then the backend packages from `backend/uv.lock`.
2. Creates `.env` with random per-device secrets (`dev.py init-secrets`). `.env` is git-ignored.
3. Node.js 26.14.0 (MSI, SHA-256 checked against nodejs.org).
4. Temurin 21 JRE through winget, if no Java 21 is found.
5. PostgreSQL 18.7 (EDB installer, unattended) as service `postgresql-x64-18` on 127.0.0.1:5432.
6. Neo4j 2026.10.2 (zip from dist.neo4j.org, SHA-256 checked) in `C:\finwoven-tools`, installed
   as service `neo4j` running under a dedicated local account `finwoven-neo4j`, on Java 21.
7. Both services set to Manual start; your user may start and stop them without admin rights.

## 3. First run (a new, normal PowerShell window, in the Finwoven folder)

Open a new window so it picks up the PATH changes the installer made (uv, Node, Java).

```powershell
uv sync --locked --project backend
.\scripts\windows\start-services.ps1
uv run --project backend python scripts\dev.py doctor --require-services
uv run --project backend python scripts\dev.py init-db
uv run --project backend python scripts\dev.py migrate
uv run --project backend python scripts\dev.py migrate --database finwoven_test --skip-neo4j
uv run --project backend python scripts\dev.py seed-users
uv run --project backend python scripts\dev.py seed
```

`seed-users` writes the demo usernames and passwords to `var\seed-users.txt` (git-ignored).

## 4. Demo

```powershell
uv run --project backend python scripts\dev.py demo
```

Open http://127.0.0.1:8000 and sign in as `rm.demo` with the password from `var\seed-users.txt`.
Ctrl+C stops the API and the worker.

## 5. Full quality check

```powershell
uv run --project backend python scripts\dev.py verify
```

## 6. Stop the services when you are done

```powershell
.\scripts\windows\stop-services.ps1
```

## Troubleshooting

- `.\scripts\windows\status.ps1` shows both services and their ports.
- Neo4j logs: `C:\finwoven-tools\neo4j-community-2026.10.2\logs\`.
- "Unsupported Java ... detected": Neo4j found a Java other than 21. Re-run `install.ps1`; it
  records the Java 21 it uses as `FINWOVEN_JAVA_HOME` in `.env` (ADR-028).
- Port already in use: `dev.py doctor` names the port; stop the other program or change the
  `FINWOVEN_*_PORT` value in `.env` and re-run `install.ps1`.
- The graph page says "Graph unavailable": Neo4j is stopped; run `start-services.ps1`.
