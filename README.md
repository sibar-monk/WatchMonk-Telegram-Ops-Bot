# WatchMonk

<p align="center"><img src="assets/watchmonk-logo.png" alt="WatchMonk emblem" width="260"></p>

**Event-Driven Telegram Ops Bot with RBAC & Concurrency Lock**  
*Vigilance with Discipline.*  
Monitor · Collect · Protect · Verify

## Overview

WatchMonk is a Python-based Telegram bot for authorized infrastructure monitoring, asynchronous data collection, file validation and verified CSV reporting. Administrators can operate the pipeline while the bot remains responsive. A concurrency lock prevents overlapping pipeline runs, and role-based access control (RBAC) restricts operations.

**Technology:** Python, python-telegram-bot, asyncio, psutil, python-dotenv, JSON, CSV and SHA-256.

## Getting started

**Requirements:** Python 3.10+, a Telegram account, internet access and an authorized host.

### 1. Create a Telegram bot

1. Open the official [@BotFather](https://t.me/BotFather) chat in Telegram and send `/newbot`.
2. Choose a display name and a unique username ending in `bot`.
3. Copy the API token privately and open the new bot's chat using the link provided by BotFather.

Each installation uses its own bot and credentials.

### 2. Install dependencies

Download the repository using **Code → Download ZIP** (or clone it). Extract and open the folder containing `main.py` in a terminal or VS Code.

**Windows (PowerShell)**

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
```

**Linux/macOS**

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
[ -f .env ] || cp .env.example .env
```

### 3. Configure authorization

Open `.env`, replace the token placeholder with your BotFather token and save. To discover your numeric Telegram user ID privately, run the included helper while the main service is stopped:

**Windows:**

```powershell
.\.venv\Scripts\python.exe setup_identity.py
```

**Linux/macOS (virtual environment active):**

```bash
python setup_identity.py
```

Send the exact `identify-...` challenge shown in the terminal to your new bot's private chat within 90 seconds. The helper prints your numeric ID locally. Repeat with a different consenting account if configuring a viewer.

Complete `.env` using your own values:

```dotenv
TELEGRAM_BOT_TOKEN=your_bot_token_here
WHITELISTED_ADMINS=your_numeric_user_id_here
WHITELISTED_VIEWERS=
MAX_OBSERVATION_SECONDS=3600
```

Administrator IDs are required; viewer IDs are optional. Use comma-separated numeric IDs for multiple users, with no overlap between roles. The maximum observation setting accepts 5–3600 seconds. Never publish `.env`.

### 4. Start and stop

**Windows:**

```powershell
.\.venv\Scripts\python.exe main.py
```

**Linux/macOS (virtual environment active):**

```bash
python main.py
```

Keep the service running and send `/start` to your bot in a private Telegram chat. Use the inline menu or commands below. To stop, finalize an active run using **Stop Pipeline** where possible, then press `Ctrl+C` in the terminal. Restart with the same launch command and existing `.env`.

If the bot does not respond, check the terminal, internet connection, token and user IDs. Run only one polling process per bot token; stop the identity helper before launching the service. Restart after changing `.env`.

## Access and operations

| Command | Administrator | Viewer |
| --- | --- | --- |
| `/start` | Full menu | Restricted menu |
| `/sysinfo` | Detailed host health | Limited health summary |
| `/help` | Full help | Restricted help |
| `/run_pipeline` | Start default pipeline | Denied |
| `/status`, `/pipeline` | Pipeline state and progress | Denied |
| `/history` | Own saved reports | Denied |
| `/cancel` | Cancel custom-duration input | Denied |

Unlisted users receive `403 Forbidden: Access Denied` for protected operations. Administrators can tap concealed health values to reveal them privately. Viewers receive a coarse cached health summary (five-minute refresh, one-minute request cooldown), without detailed metrics, pipeline state or reports.

### Pipeline workflow

1. **Stage 1 — Scraping:** Collect selected local host metrics asynchronously, not external website data.
2. **Stage 2 — Vault Sorting:** Validate raw JSON, organize accepted files and quarantine invalid inputs.
3. **Stage 3 — Complete:** Generate and verify the CSV using SHA-256, deliver the report with an execution receipt and finalize the run.

The **Tasks Working Together** preset enables task-level concurrency within one pipeline. The mutex separately prevents multiple pipelines from running simultaneously. Administrators can monitor Task Activity, select custom durations, stop a run safely and retrieve their own verified reports through Saved Reports.

## Requirement coverage

| Requirement | Implementation | Source |
| --- | --- | --- |
| 1. Event-driven bot | Async handlers; environment-based credentials | `main.py`, `config.py`, `bot/bot_controller.py` |
| 2. RBAC | Reusable authorization; 403 denial | `bot/auth.py` |
| 3. Security audit | User ID, username, operation and UTC timestamp | `bot/auth.py` |
| 4. Interactive `/start` | Role-specific inline menus | `bot/bot_controller.py`, `bot/ui.py` |
| 5. `/sysinfo` | OS, architecture, Python, memory, disk and pipeline state | `bot/system_info.py`, `bot/telemetry.py` |
| 6. Background pipeline | Async collection; blocking work delegated to threads | `pipeline/runner.py` |
| 7. Concurrency lock | `asyncio.Lock`; duplicate run rejected with 409 | `pipeline/runner.py` |
| 8. Responsive monitoring | Health access during execution; active admin view refreshes | `bot/bot_controller.py`, `bot/telemetry.py` |
| 9. Verified report | CSV delivery; count, duration, quarantine count and SHA-256 receipt | `pipeline/vault.py`, `pipeline/report.py`, `bot/bot_controller.py` |
| 10. Error handling | Configuration checks, partial results, delivery handling and lock release | `config.py`, `pipeline/runner.py`, `bot/bot_controller.py` |
| Bonus: live progress | Three-stage updates using `edit_message_text` | `bot/bot_controller.py`, `pipeline/runner.py` |

## Demonstration and verification

1. Send `/start` as an administrator and open **System Health**.
2. Open **Run Pipeline**, choose **Tasks Working Together**, set a duration (e.g., 30 seconds) and optionally enable harmless demo fixtures for quarantine. Select **Run Selected Pipeline**.
3. During execution, open **Task Activity** and **System Health**. Send `/run_pipeline` again to verify `409 Conflict: Pipeline already running`.
4. Observe the three progress stages, CSV delivery and receipt. Retrieve the report through **Saved Reports**. Compare its SHA-256 digest with the receipt using `Get-FileHash -Algorithm SHA256 -LiteralPath 'actual_report.csv'` in PowerShell (Linux: `sha256sum`; macOS: `shasum -a 256`). Replace the example filename with the downloaded CSV filename.
5. Review **Access Control Overview** and the isolated RBAC demonstration. Test a configured viewer and an unlisted account to verify restricted access and 403 denial. Review `logs/security_audit.log` privately for denied operations.

## Interface and workflow snapshots

- [01 — Event-Driven Interaction](screenshots/01-event-driven-interaction.png)
- [02 — Non-Blocking Asynchronous Execution](screenshots/02-non-blocking-asynchronus-execution.png)
- [03 — Reusable RBAC Gatekeeper](screenshots/03-reusable-rbac-gatekeeper.png)
- [04 — Concurrency Mutex Lock](screenshots/04-concurrency-mutex-lock.png)
- [05 — Pipeline Custom Duration](screenshots/05-pipeline-custom-duration.png)
- [06 — Pipeline Stage 1: Scraping](screenshots/06-pipeline-stage1-scraping.png)
- [07 — Pipeline Stage 2: Vault Sorting](screenshots/07-pipeline-stage2-vault-sorting.png)
- [08 — Pipeline Stage 3: Completion](screenshots/08-pipeline-stage-3-completion.png)
- [09 — Verified CSV Delivery](screenshots/09-verified-csv-delivery.png)
- [10 — Viewer Rate Limiting](screenshots/10-viewer-rate-limiting.png)

## Repository structure

```text
main.py              # Entry point
config.py            # Configuration
setup_identity.py    # Private ID discovery
bot/                 # Telegram, RBAC and telemetry
pipeline/            # Collection, validation and reports
assets/              # Branding and role headers
demo_files/          # Validation fixtures
screenshots/         # Demonstration evidence
requirements.txt     # Dependencies
.env.example         # Configuration template
.gitignore           # Private/generated file exclusions
README.md            # Documentation
```

## Security and operating boundaries

Use only on authorized hosts and in private Telegram chats. The lock is process-local; the vault organizes validated files rather than encrypting them. SHA-256 verifies file integrity, not the accuracy of measurements. Concealed Telegram values are presentation-level masking, not encryption.

Keep bot tokens, real user IDs, `.env`, runtime logs, workspaces and generated reports out of version control. Publish only sanitized screenshots. If a token is exposed, revoke it through BotFather and replace it locally.
