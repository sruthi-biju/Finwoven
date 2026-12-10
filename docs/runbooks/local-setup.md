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

## 2b. No administrator rights? (work laptops) Use the per-user setup instead of step 2

If `install.ps1` says "Run this script from an elevated PowerShell" and you cannot run
PowerShell as Administrator, use `install-user.ps1`. It needs no elevation: everything goes in
`%LOCALAPPDATA%\finwoven-tools` under your own profile, nothing becomes a Windows service, and
no winget, MSI or UAC prompt is used. PostgreSQL and Neo4j then run as your own background
processes on 127.0.0.1 only.

In a normal (not administrator) **PowerShell** window, not Command Prompt, in the Finwoven
folder (for example `C:\Users\<you>\Desktop\finwoven\Finwoven`):

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\windows\install-user.ps1
```

It first sets `UV_SYSTEM_CERTS=true` and `NODE_USE_SYSTEM_CA=1` for your user, so uv and npm
trust the Windows certificate store. Work networks that inspect HTTPS re-sign it with a company
certificate that only that store has; without this, downloads fail with "invalid peer
certificate: UnknownIssuer". Then it installs, in order (re-running is safe; finished steps are
skipped):

1. uv 0.13.13 (per-user installer) and Python 3.14, then the backend packages.
2. `.env` with random per-device secrets, plus `FINWOVEN_SERVICE_MODE=user`.
3. Node.js 26.14.0 from the nodejs.org zip (SHA-256 checked), added to your user PATH.
4. Java 21 (Temurin JRE zip from Adoptium, SHA-256 checked). It prints the exact release it
   used; pass `-JavaRelease jdk-21.0.x+y` to pin a specific one.
5. PostgreSQL 18.7 from EDB's binaries zip; a new database cluster in
   `finwoven-tools\pgdata` with password login (scram-sha-256), listening on 127.0.0.1 only.
6. Neo4j Community 2026.10.2 zip (SHA-256 checked), localhost only, password from `.env`.
7. Starts both. Close the window when it prints `Done`.

Then continue with step 3 below in a **new** PowerShell window (so it sees the new PATH). The
same `start-services.ps1`, `stop-services.ps1` and `status.ps1` work: they read
`FINWOVEN_SERVICE_MODE=user` from `.env` and start or stop your processes instead of services.

Differences from the service setup:

- PostgreSQL and Neo4j stop when you sign out or restart. Run
  `.\scripts\windows\start-services.ps1` again after signing in.
- `stop-services.ps1` ends Neo4j's process (there is no service manager to ask). Neo4j
  replays its transaction log on the next start, so committed data is kept.
- Logs: `finwoven-tools\logs\postgresql.log` and
  `finwoven-tools\neo4j-community-2026.10.2\logs\console.log`.

What the script cannot fix on a managed laptop, and the message you will see:

- "Download failed from <site>": a proxy or firewall blocks that site. Ask IT to allow it
  (astral.sh, github.com, pypi.org, nodejs.org, api.adoptium.net, get.enterprisedb.com,
  dist.neo4j.org), or download the named file yourself into `finwoven-tools\downloads` with
  the name shown and re-run.
- "blocked by a device policy (AppLocker, WDAC or similar)": IT does not allow programs to run
  from your profile folder. Ask IT to allow `%LOCALAPPDATA%\finwoven-tools`, or use another
  device.
- "Required uv version `==0.13.13` does not match the running version": an older uv was
  already installed and comes first on PATH. The installer adds a marked line to your
  PowerShell profile (`Documents\WindowsPowerShell\profile.ps1` and
  `Documents\PowerShell\profile.ps1`) so new windows use its uv; in a window that is already
  open run `$env:Path = "$env:USERPROFILE\.local\bin;$env:Path"`. `status.ps1` shows which uv
  a window runs.
- "VCRUNTIME140.dll is missing": PostgreSQL needs the Microsoft Visual C++ 2015-2022 runtime,
  which most Windows devices already have; if not, ask IT to install it.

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
uv run --project backend python scripts\dev.py reconcile
```

`seed` simulates the synthetic source systems (1,000 retail and 100 corporate customers over 12
months, about 250,000 records), lands them and loads them into the canonical tables. Expect a
few minutes on an 8 GB device. For a quick check use `seed --scale tiny` (24 customers). Running
`seed` again with the same seed changes nothing; a different `--seed` on the same database is
refused (reset the dev database first). The worker then projects every changed customer to
Neo4j when `demo` or `run` starts. `reconcile` prints the source reconciliation report (see
section 7).

Keep the repository outside OneDrive (or any synced folder): sync clients lock files that uv,
npm and the databases' tools write, and they upload the git-ignored `.env` and `var\` folder.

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

## 7. Phase 1: source data, ingestion and reconciliation

Upgrading a device that ran Phase 0 (PowerShell, not Command Prompt, in the Finwoven folder):

```powershell
git pull
uv sync --locked --project backend
.\scripts\windows\start-services.ps1
uv run --project backend python scripts\dev.py migrate
uv run --project backend python scripts\dev.py migrate --database finwoven_test --skip-neo4j
uv run --project backend python scripts\dev.py seed
uv run --project backend python scripts\dev.py reconcile
uv run --project backend python scripts\dev.py demo
```

`migrate` removes the Phase 0 demo customers (PostgreSQL migration 0004 drops
`synthetic_customer`; Neo4j migration V0003 deletes the old Customer and Product nodes). The
customer list now shows canonical parties (persons first, then organizations) with their
current holdings; the graph shows accounts, loans, cards, policies, wealth holdings,
complaints, the relationship manager and verified corporate relations.

Other commands:

- `dev.py ingest`: load any landed source records that are still waiting (safe to re-run).
- `dev.py reconcile --json`: the same report as JSON.

Reading the reconciliation report: each check prints PASS or BREAK with examples. With
simulated data, BREAK lines are expected where the simulator injected defects (for example a
dropped transaction makes a balance differ). The "injected defects found" table compares what
ingestion flagged with the simulator's ground truth; `RESULT: PASS` means every break is
explained by an injected defect and no rule fired without one. This is evidence about the
pipeline on synthetic data only, not about real bank data.

Optional, owner-run: derive two simulator parameters from the approved public datasets
(UCI Bank Marketing, CC BY 4.0; IBM AML, CDLA-Sharing-1.0). Download them yourself, put them in
`var\reference\` (git-ignored, never committed), then:

```powershell
uv run --project backend python -m finwoven_sim derive --uci var\reference\bank-additional-full.csv --ibm-aml var\reference\HI-Small_Trans.csv
```

This writes aggregate parameters with their citations to `simulator\finwoven_sim\derived_params.json`;
until then the simulator uses hand-set values marked as such (docs/data-sources/reference-datasets.md).

## 8. Phase 2: identity review, history, graph rebuild, backup

Upgrading a device that ran Phase 1 (PowerShell, not Command Prompt, in the Finwoven folder).
`init-secrets` only adds what is missing: here the new `FINWOVEN_MATCH_KEY_SECRET` (the key for
the hashed synthetic ID, birth date and mobile). Keep `.env` as it is afterwards: changing that
secret makes stored match keys useless.

```powershell
git pull
uv sync --locked --project backend
.\scripts\windows\start-services.ps1
uv run --project backend python scripts\dev.py init-secrets
uv run --project backend python scripts\dev.py migrate
uv run --project backend python scripts\dev.py migrate --database finwoven_test --skip-neo4j
uv run --project backend python scripts\dev.py graph-rebuild
```

`graph-rebuild` is needed once: the graph now keeps every version of each relationship with its
dates, and the old Phase 1 edges have none. It ends with a count check (`RESULT: PASS`).

The Phase 1 data on the device has no identity attributes, so no identity review cases appear
for it. To see Phase 2 end to end, replace the synthetic data with a new simulation. This
DELETES the dev data (synthetic, regenerated by `seed`) and creates new demo passwords in
`var\seed-users.txt`:

```powershell
uv run --project backend python scripts\dev.py reset-dev --yes
uv run --project backend python scripts\dev.py seed
uv run --project backend python scripts\dev.py reconcile
uv run --project backend python scripts\dev.py demo
```

What to look at:

- Identity review (sign in as `compliance.demo`): `GET /api/v1/identity/cases` lists open
  cases (unverified or conflicting cross-references, candidate matches, possible duplicates)
  with the matched attribute kinds, never the values. `POST /api/v1/identity/cases/{id}/decision`
  with `{"decision": "approve"}` or `"reject"`; the worker applies it, releases or rejects the
  held source records, and re-projects the parties. Merges never delete: `GET
  /api/v1/identity/merges` and `POST /api/v1/identity/merges/{id}/split` undo one. RMs cannot
  decide. The screens for this come with the Phase 4 UI; until then use the API docs page at
  http://127.0.0.1:8000/docs while signed in.
- History: `GET /api/v1/customers/{id}/graph?valid_at=2026-06-20&known_at=2026-07-20T00:00:00Z`
  shows the relationships that applied on 20 June as the platform knew them on 20 July.
  `known_at` needs a UTC offset (`Z`) and cannot be in the future.
- Pipeline health (sign in as `admin.demo` or `compliance.demo`):
  `GET /api/v1/admin/pipeline-health` shows pending and failed events, the oldest waiting
  event, measured projection lag (p50, p95, max) and whether the worker is alive.
- `reconcile` now also prints "identity links checked against ground truth ... linked to the
  wrong person: 0"; any wrong link fails the run.

Graph rebuild and check (safe; the graph is rebuilt from PostgreSQL):

```powershell
uv run --project backend python scripts\dev.py graph-rebuild --check-only
uv run --project backend python scripts\dev.py graph-rebuild --all
```

Backup and restore. Backups go to `var\backups\<UTC time>\` (git-ignored; they hold synthetic
data, password hashes and hashed identity keys, so keep them on the device). `.env` is not
included; a restore needs the same `FINWOVEN_MATCH_KEY_SECRET`.

```powershell
uv run --project backend python scripts\dev.py backup
# stop `demo` / `run` / `worker` first (Ctrl+C), then:
uv run --project backend python scripts\dev.py restore --yes
```

`restore` uses the latest backup (or `--from var\backups\<folder>`), replaces the dev
database, migrates it, and rebuilds the graph. To also back up the graph itself, Neo4j
Community must be stopped (PowerShell as Administrator):

```powershell
Stop-Service neo4j
uv run --project backend python scripts\dev.py backup --with-neo4j
Start-Service neo4j
# restoring that graph dump later:
Stop-Service neo4j
uv run --project backend python scripts\dev.py restore --with-neo4j --yes
Start-Service neo4j
```

## 9. Phase 3: insights (opportunities, attention flags, needs, next best action)

Upgrading a device that ran Phase 2 (PowerShell, not Command Prompt, in the Finwoven folder):

```powershell
git pull
uv sync --locked --project backend
.\scripts\windows\start-services.ps1
uv run --project backend python scripts\dev.py migrate
uv run --project backend python scripts\dev.py migrate --database finwoven_test --skip-neo4j
uv run --project backend python scripts\dev.py seed-users
uv run --project backend python scripts\dev.py demo
```

- `migrate` adds the rule sets (0007), the synthetic marketing consent feed (0008) and the
  insight tables (0009).
- `seed-users` also loads rule set version 1 for each engine, labelled
  "seed_illustrative": illustrative, uncalibrated thresholds, not approved by a reviewer.
- Data seeded before Phase 3 has no consent records, so every sales suggestion is blocked
  ("consent_unknown") until you re-seed: `dev.py reset-dev --yes` then `dev.py seed` (this
  DELETES the synthetic dev data and regenerates it).
- When the worker starts it queues every customer whose insights are older than today, then
  recomputes a customer whenever their data changes and once a day.

Check it (API only in Phase 3; screens come in Phase 4). Sign in as the RM user in the browser,
then open in the same browser:

- `/api/v1/customers/<customer id>/insights`: the current snapshot with its candidates
  (eligible or blocked, with reasons), attention flag (tier, signals, unknowns, alternative
  explanations), needs (explicit, inferred, unknown) and ranked actions ending in "no action".
- `/api/v1/customers/<customer id>/insights?known_at=2026-12-09T10:00:00Z`: what was shown
  at that time.
- `/api/v1/evidence/<insight id>`: the records and feature values behind one insight.

The attention flag is a tier for review, not a probability. Synthetic results say nothing about
how the rules would perform on real customers.

## 10. Phase 4: Customer 360, graph explorer, action queue, assistant

Upgrading a device that ran Phase 3 (PowerShell, not Command Prompt, in the Finwoven folder):

```powershell
git pull
uv sync --locked --project backend
.\scripts\windows\start-services.ps1
uv run --project backend python scripts\dev.py migrate
uv run --project backend python scripts\dev.py migrate --database finwoven_test --skip-neo4j
uv run --project backend python scripts\dev.py seed-users
uv run --project backend python scripts\dev.py demo
```

- `migrate` adds user scope (0010), the action queue (0011) and the assistant gap log (0012).
- `seed-users` links `rm.demo` to the synthetic RM with the most customers and `manager.demo`
  to that RM's branch. Each sees only those customers.
- Sign in at http://127.0.0.1:8000 and try:
  - `rm.demo`: Portfolio, Customers (search, filters, paging, Export CSV), a customer's
    Overview, Insights and actions (Add to queue, Record no action), Graph (point in time,
    compare, lenses, table) and Ask (the assistant answers from records with citations, and
    declines predictions, advice and actions).
  - `manager.demo`: Action queue "Needs my approval" (sales follow-ups) and Team.
  - `compliance.demo`: choose a purpose at the top before opening customers; Identity review,
    Rule sets, Assistant gaps.
  - `admin.demo`: System health (with pipeline), Rule sets, Assistant gaps; no customer data.
- The assistant uses no language model unless you switch one on (section 12). Questions it cannot answer with an
  approved tool appear in Assistant gaps with personal details removed and are deleted after
  FINWOVEN_ASSISTANT_GAP_RETENTION_DAYS (default 180).

## 11. Phase 5A: wealth profile and readiness gates (optional module)

Wealth is off by default; core works the same without it. To try it (PowerShell, from the repo):

```powershell
python scripts/dev.py migrate                 # applies 0013
python scripts/dev.py seed-users              # adds questionnaire v1 and policy v1 (illustrative)
# in .env set FINWOVEN_FEATURE_WEALTH=true, then:
uv run --project backend python scripts\dev.py sim wealth --seed 42   # synthetic fact-finds
python scripts/dev.py run
```

Sign in as `rm.demo`, open a customer, then the Wealth tab. "Run readiness check" stores a
result with the versions it used. Missing, stale, unverified or disputed inputs, no consent or
unconfirmed answers make it say "Review required". It is a discussion gate, not advice.
Compliance can read with a stated purpose and approve new policy versions through
`/api/v1/wealth/policies` (four eyes). Turning the flag off hides the tab and every wealth route
answers 404; the data stays.

## 12. Optional: let the assistant use an AI model (your API key)

Off by default. With it off, nothing changes: the assistant answers from records and fixed
rules. With it on, the model only **rewords** statements the assistant has already checked
against the records. It never picks tools, never writes SQL or Cypher, never sees your question
text or notes people wrote, and any reworded statement whose numbers or record ids differ from
the original is thrown away. If the gateway is slow, down, or the spend cap is reached, answers
fall back to the rule text.

**Where the key goes.** Only in your own `.env` file in the Finwoven folder (it is git-ignored).
Never in `.env.example`, chat, e-mail, a screenshot or a commit. If you ever pasted it anywhere
else, rotate it in the gateway first and use the new one.

1. Upgrade (PowerShell, not Command Prompt, in the Finwoven folder):

   ```powershell
   git pull
   uv sync --locked --project backend
   uv run --project backend python scripts\dev.py migrate
   uv run --project backend python scripts\dev.py migrate --database finwoven_test --skip-neo4j
   ```

   `migrate` adds the spend ledger (0014).

2. Open `.env` in Notepad (`notepad .env`) and add or edit these lines. Copy the new lines from
   `.env.example` if they are missing:

   ```text
   FINWOVEN_LLM_BASE_URL=https://<your gateway>/v1
   FINWOVEN_LLM_API_KEY=<your key>
   FINWOVEN_LLM_MODEL=azure/genailab-maas-gpt-4.1-mini
   FINWOVEN_LLM_SPEND_CAP_USD=20
   FINWOVEN_LLM_PRICE_INPUT_PER_MTOK_USD=<gateway price per million input tokens>
   FINWOVEN_LLM_PRICE_OUTPUT_PER_MTOK_USD=<gateway price per million output tokens>
   ```

   Keep `FINWOVEN_LLM_ENABLED=false` for now. The cap is the total the app may ever spend
   (across restarts); keep it below your credit to leave room for the gateway's own rounding.

3. Confirm the base URL and model id (spends nothing):

   ```powershell
   uv run --project backend python scripts\dev.py llm-check --models
   ```

   It lists the gateway's model ids. A 404 usually means the URL needs `/v1` at the end; 401
   means the key was refused. Copy your model id exactly.

4. Switch on and test with one tiny prompt (counted against the cap):

   ```powershell
   uv run --project backend python scripts\dev.py set-env FINWOVEN_LLM_ENABLED true
   uv run --project backend python scripts\dev.py llm-check
   ```

   It checks that the model is listed, compares your configured prices with the gateway's if it
   publishes them (it warns if yours are lower), sends "Reply with the single word: ready", and
   prints the reply, tokens, cost and total spend. The key is never printed.

5. Restart `dev.py demo`. A customer's **Ask** tab shows "AI wording: <model>" (or "AI wording
   stopped: spend cap"). Admin and compliance can see spend so far at
   `GET /api/v1/assistant/status`; nobody can see the key or URL through the app.

To switch off: `dev.py set-env FINWOVEN_LLM_ENABLED false` and restart. When the cap is reached
the app stops calling the model by itself; raise `FINWOVEN_LLM_SPEND_CAP_USD` only if your credit
allows, then restart. Company network: if `llm-check` cannot connect, check VPN and
`HTTPS_PROXY`; if a proxy re-signs TLS, point `FINWOVEN_LLM_CA_BUNDLE` at its PEM root.

Only synthetic data is sent. The gateway belongs to someone else: use it only as its owner's
terms allow.

## 13. Phase 5B: sector research and market intelligence (optional module)

Also behind `FINWOVEN_FEATURE_WEALTH`. Everything shown is a labelled synthetic research
fixture, not market data or advice. PowerShell, from the repo:

```powershell
uv run --project backend python scripts\dev.py migrate                 # applies 0015
# with FINWOVEN_FEATURE_WEALTH=true in .env:
uv run --project backend python scripts\dev.py sim research          # loads the synthetic feed, refreshes dossiers
uv run --project backend python scripts\dev.py run
```

`dev.py seed` runs the research step for you when the flag is on. The load prints what it
accepted, skipped as duplicates and rejected with reasons (unverified or unregistered source,
excerpt not permitted, forecast without assumptions, unmapped sector, conflicting redelivery).

Sign in as `rm.demo` and open **Sector research**: pick a sector, read historical figures,
forecasts and assumptions separately, events with their stages, and aggregate sentiment. Enter a
business date or an "as known at" time and press Replay to see what was known then. Robotics
shows a stale flag and Cybersecurity a suppressed sentiment sample on purpose. Sign in as
`compliance.demo` and open **Research review** to approve or reject material events; an
approved event becomes usable in the dossier.

## 14. Phase 5C: sector interest, product comparison and allocation scenarios (optional module)

Also behind `FINWOVEN_FEATURE_WEALTH`. Product terms, sector breakdowns and return assumptions
are synthetic and illustrative; a scenario is not a forecast and not advice. PowerShell:

```powershell
uv run --project backend python scripts\dev.py migrate          # applies 0016
uv run --project backend python scripts\dev.py seed-users       # adds allocation policy v1 (illustrative)
# with FINWOVEN_FEATURE_WEALTH=true in .env:
uv run --project backend python scripts\dev.py sim research     # also loads product terms and simulated interests
uv run --project backend python scripts\dev.py run
```

(`dev.py sim <args>` runs the simulator with the right import paths; plain
`python -m finwoven_sim` fails with "No module named finwoven_sim".)

Sign in as `rm.demo`, open a customer with consent and goals, then the Wealth tab:
- **Sector interests**: what the customer said (interested, unsure, not interested), newest per
  sector. "Record interest" adds a new answer; it orders the discussion and never makes a
  product eligible. Each answer also appears in the graph as an INTERESTED_IN link to the sector.
- **Products and scenarios**: pick a goal. Products that can be discussed come first, ordered by
  goal fit, declared interest, diversification and evidence; the rest are hidden behind a button
  with their reasons (research only, not ready, stale terms or research, lock-up after the goal,
  not approved for distribution). IPOs and pre-IPO shares are never allocated.
- **Allocation scenario**: enter an amount up to the verified investable surplus. The engine
  splits it with capped equal weights (20% per product, 10% per issuer and 35% per sector,
  looked through funds), shrinks the risky share to fit the loss budget, leaves out products
  whose share would fall under their minimum, and keeps the rest in deposits. It shows fees,
  downside / base / upside values after fees, the stress loss and the "no new investment"
  alternative. Every run is stored with its inputs and policy version.

Most synthetic fact-finds have declared (unverified) expenses or surplus, so readiness says
"Review required" and every product is gated. To see a full scenario, record the two facts as
verified (Financial facts, "Add or correct", with a note naming the document checked) and run
the readiness check again. Compliance approves new allocation policy versions through
`/api/v1/wealth/allocation-policies` (four eyes).

## 15. Phase 5D: education, knowledge checks, choices and awareness (optional module)

Also behind `FINWOVEN_FEATURE_WEALTH`. Topic cards and knowledge forms are illustrative and not
validated; the awareness report shows associations in synthetic data, never effects. PowerShell:

```powershell
uv run --project backend python scripts\dev.py migrate          # applies 0017
uv run --project backend python scripts\dev.py seed-users       # adds 7 topic cards and knowledge forms A and B
# with FINWOVEN_FEATURE_WEALTH=true in .env:
uv run --project backend python scripts\dev.py sim education    # synthetic sessions, checks, choices, opt-outs
uv run --project backend python scripts\dev.py run
```

(`dev.py seed` runs the education step for you when the flag is on.)

Sign in as `rm.demo`, open a customer with consent, then the Wealth tab, **Education and
choices**:
- Topic cards (inflation, compounding, diversification, volatility, liquidity, fees, loss) give
  what it is, why it matters, upside, downside and uncertainty side by side.
- "Record session" notes which cards you covered. "Record knowledge check" records the
  customer's own answers before (form A) and after (form B); a skipped question is unanswered,
  not wrong, and the score is 100 x correct / answered. The answer key never leaves the server.
- "Record choice" documents the customer's own decision: no action, keep saving, decide later,
  not interested, or discuss with an adviser. It needs the customer's confirmation that it is
  their own decision. Investing itself goes through the adviser-reviewed plan (Phase 5E).
- "Record opt-out" stops education for that customer: nothing is offered and no sessions or
  checks can be recorded until an opt-in is recorded. Choices can still be recorded.

Open **Awareness** for the report over your own customers (RM), your branch (manager) or
everyone with a stated purpose (compliance): knowledge before and after for customers with both
checks, the informed-choice rate (no action counts), the choice mix and how stated sector
interest moved. Groups smaller than 5 customers are hidden. Content changes go through
`/api/v1/wealth/education/content` (draft by one compliance user, approval by another).

## 16. Phase 5E: meeting plans, adviser review, wealth tools and the wealth graph lens

Also behind `FINWOVEN_FEATURE_WEALTH`. A plan is meeting material, not advice; nothing places an
order, trade or contact. PowerShell:

```powershell
uv run --project backend python scripts\dev.py migrate          # applies 0018
uv run --project backend python scripts\dev.py seed-users       # adds adviser.demo (password in var\seed-users.txt)
uv run --project backend python scripts\dev.py graph-rebuild    # puts existing goals and plans in the graph
uv run --project backend python scripts\dev.py run
```

1. As `rm.demo`, open a customer whose readiness allows a scenario (Wealth tab), run a feasible
   scenario under **Products and scenarios**, then **Meeting plans** > "Build plan". Tick the
   follow-up box only if the customer agreed to one. The plan shows the split next to "no new
   investment", questions, disclosures and the products that stay blocked.
2. "Submit for adviser review". If you change a fact, goal or answer first, the plan shows
   "Stale" and cannot be submitted: build a new one (the old one is withdrawn).
3. Sign in as `adviser.demo`: **Plan review** lists submitted plans. Approving needs all four
   checks; rejecting needs a note. An adviser cannot review a plan they wrote.
4. Back as `rm.demo`, "Record outcome": accepted (approved, current plans only), declined, no
   action, cancelled or complaint. **Awareness** now shows plan approval and outcome counts
   (groups under 5 hidden).
5. Graph tab > lens **Wealth** highlights goals, plans, sectors of interest, investments and
   profile facts.

Wealth tools for signed-in users: `GET /api/v1/tools/wealth` lists them;
`POST /api/v1/tools/wealth/<name>` runs one (read-only, audited).

## 17. Phase 6: benchmarks, erasure, retention and the restore drill

PowerShell, from the repository folder:

```powershell
uv run --project backend python scripts\dev.py migrate           # applies 0019 (erasure)
uv run --project backend python scripts\dev.py drill             # timed backup + restore check
uv run --project backend python scripts\dev.py backup --prune-days 35        # lists old backups
uv run --project backend python scripts\dev.py backup --prune-days 35 --yes  # deletes them
```

**Restore drill.** Backs up the dev database, restores the copy into a scratch database
`finwoven_drill`, compares every table's row count and the migration revision, then drops the
scratch database (`--keep` keeps it). Needs `FINWOVEN_PG_SUPERUSER_PASSWORD` in `.env`. The report
goes to `var\drill\<time>\`. The dev database and graph are not changed. Times are for your
device and data size only.

**Erasing a customer's wealth data** (flag on). As `rm.demo`, Wealth tab > **Erase wealth data**
> "Request erasure" with the reason. As `compliance.demo`, **Erasure requests** > Approve (or
Reject with a note). Approval deletes the fact-find, goals, answers, readiness results,
interests, scenarios, education records, choices and plans at once; core records, decision
snapshots and the audit trail stay. Nobody can decide their own request. Backups made before the
erasure still contain the data until you prune them.

**Retention.** docs/governance/retention-policy.md lists every table's rule. The worker purges
assistant gaps (180 days), wealth idempotency keys (30 days) and expired sessions daily.

**Benchmark.** Runs on GitHub (owner's choice 2026-12-10): Actions > bench > Run workflow, or a
commit message containing `[bench]` on the branch. Locally, against a running app:

```powershell
uv run --project backend python scripts\dev.py bench --setup --sessions 20
uv run --project backend python scripts\dev.py bench --sessions 20 --duration 300
```

Reports go to `var\bench\<time>\report.md`. Results are measurements, not service levels.

## 18. Wealth tracking: broker feed, prices, review cases and the workbook stand-ins

Needs the wealth flag on (`FINWOVEN_FEATURE_WEALTH=true` in `.env`). PowerShell, from the
repository folder:

```powershell
uv run --project backend python scripts\dev.py migrate                     # applies 0021 (tracking)
uv run --project backend python scripts\dev.py sim tracking                # synthetic broker feed + prices
uv run --project backend python scripts\dev.py sim workbook C:\path\Finwoven.xlsx --report-only
uv run --project backend python scripts\dev.py sim workbook C:\path\Finwoven.xlsx   # loads stand-ins
```

(Ubuntu: the same commands with `/` paths.) `dev.py seed` runs `sim tracking` for you when the
flag is on.

**What the simulator plants** (first 7 customers with wealth consent): a price target that a
fresh price crosses, a target whose price is stale (no alert), a broker statement that differs
from the trades, a late sale that explains a discrepancy (its case is withdrawn), a joint account
at 50% each, and an account whose access ended (a later delivery is quarantined). It also sends a
delivery for an unknown account, which is quarantined.

**Workbook.** Only the securities sheet is read. `--report-only` lists accepted rows and every
rejected row with its reason. Loading stores synthetic stand-ins (tickers WB001..., fictional
names, prices scaled by a seeded factor, source "workbook-shape-synthetic"); no real name or
price from the file enters the database. The research, links, reference and OCR sheets are never
read. Keep the workbook outside the repository.

**In the web.** As `rm.demo`, open a customer, Wealth tab: **Tracked portfolio** (value with
partial-total warning, cost, income, holdings with price date and broker statement status,
Refresh, Download snapshot), **Review questions** (Close with an outcome and note, or Defer),
**Price targets** (Add target, Withdraw) and **Monthly reviews** (record the last completed
month). As `manager.demo` or `compliance.demo`, **Awareness** shows **Tracking health**.
Advisers do not see tracking.

## Troubleshooting

- `.\scripts\windows\status.ps1` shows both services (or, in user mode, both processes) and
  their ports.
- Neo4j logs: `C:\finwoven-tools\neo4j-community-2026.10.2\logs\`.
- "Unsupported Java ... detected": Neo4j found a Java other than 21. Re-run `install.ps1`; it
  records the Java 21 it uses as `FINWOVEN_JAVA_HOME` in `.env` (ADR-028).
- Port already in use: `dev.py doctor` names the port; stop the other program or change the
  `FINWOVEN_*_PORT` value in `.env` and re-run `install.ps1`.
- The graph page says "Graph unavailable": Neo4j is stopped; run `start-services.ps1`.
