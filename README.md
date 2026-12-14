# PulseEvents — Intelligent Event Recommendation Platform

PulseEvents is a web application built with **Django**, **SQLite**, and **Scikit-Learn** that helps users discover tech events, filter by themes and schedule, save favorite events, and receive personalized AI recommendations.

---

## Quick Start (Starting from Nothing)

You do **not** need to install packages manually or configure the database by hand. Use the included setup-and-launch script for your system and watch each step run automatically.

### Windows (Recommended: One Click)

1. Download or extract the project folder anywhere on your computer.
2. Double-click **`start.bat`** (or open PowerShell / Command Prompt in the project folder and run `.\start.bat`).
3. Leave the terminal window open while you watch Steps 1 through 7 run automatically — it downloads any missing requirements, prepares the database and AI model, and opens PulseEvents in your browser.

> If Windows Defender SmartScreen asks for confirmation when opening a `.bat` file, click **More info** → **Run anyway**.

### macOS / Linux

Open a terminal inside the project folder and run:

```bash
chmod +x start.sh
./start.sh
```

> **Prerequisite on macOS/Linux:** Python 3.10+ (`brew install python` on macOS, or `sudo apt update && sudo apt install -y python3 python3-venv python3-pip` on Ubuntu/Debian). The script verifies this at Step 1 and guides you if missing.

---

## What the Launch Script Does (Step by Step)

Every time you launch **`start.bat`** or **`start.sh`**, it prints clear live progress through all 7 steps (and skips already-completed downloads on future runs so subsequent launches start in seconds):

| Step | Action | Details |
| --- | --- | --- |
| **1/7** | Check Python 3.10+ | Locates Python; on Windows, automatically installs Python 3.12 via `winget` if missing. |
| **2/7** | Create `.venv` | Creates an isolated Python virtual environment in `.venv/` so nothing pollutes your system Python. |
| **3/7** | Install libraries | Downloads and installs `Django`, `scikit-learn`, `numpy`, `scipy`, and `joblib` from `requirements.txt`. |
| **4/7** | Configure SQLite DB | Runs Django migrations to create/verify the 4 clean tables (`events`, `users`, `interactions`, `themes`). |
| **5/7** | Seed initial data | Ensures default themes, default Admin/Demo accounts, and sample events from `data/sample.xlsx` are loaded (without overwriting existing data). |
| **6/7** | Prepare AI model | Trains (or verifies) the Scikit-Learn recommendation bundle at `ml_artifacts/recommender_model.joblib`. |
| **7/7** | Launch & open browser | Picks a free local port (`8000` by default), prints your links and credentials, opens the site automatically, and starts the server. |

Want to run **only the installation/setup steps** without starting the server yet?

```powershell
.\start.bat --setup-only
```

---

## Default Accounts & URLs

Once running (default port `8000`):

| Page | URL | Who Can Access |
| --- | --- | --- |
| **Main Platform (Explorer / Recommendations / Saved)** | `http://127.0.0.1:8000/` | Any logged-in user |
| **Sign In** | `http://127.0.0.1:8000/login/` | Everyone |
| **Create Account** | `http://127.0.0.1:8000/signup/` | Everyone |
| **Admin Management Dashboard** | `http://127.0.0.1:8000/manage/` | Staff / Admin only |
| **SQLite Database Viewer (4 tables)** | `http://127.0.0.1:8000/db/` | Staff / Admin only |

### Pre-configured Login Accounts

| Role | Email | Password |
| --- | --- | --- |
| **Administrator** (full access + `/manage/` + `/db/`) | `admin@pulseevents.com` | `admin1234` |
| **Demo User** (explorer, search, save, AI recommendations) | `demo@pulseevents.com` | `demo1234` |

You can also click **Créer un compte** on the login page to register your own account.

---

## Key Features

- **Mandatory Authentication & First-Name Greeting**: Custom email/password authentication with case-insensitive duplicate email protection across active and inactive accounts.
- **Live Search & Compact Multi-Criteria Filters**:
  - Instant search-as-you-type across event titles, organizers, and themes (with bilingual FR/EN keyword synonyms).
  - Compact **Thèmes ▾** multi-select checkbox dropdown (strict `AND` filtering) and **Filtres ▾** dropdown (date preset, custom date range, time slot, sort order), applied cleanly on **Apply**.
- **Event Detail Pop-up**: Click any event card to view its image, full presentation description, organizer, schedule, tags, external link (`Voir l'événement →`), and `Ça m'intéresse` toggle (syncs real `attendee_count` in SQLite).
- **Hybrid Machine Learning Recommender**:
  - Uses **TF-IDF** (event titles, organizers, and weighted themes), **TruncatedSVD** (LSA), **KMeans** diversity clustering (cold start), **Ridge** regression (learned online per user from interactions), **cross-topic co-occurrence affinity** learned from `data/courses.csv` + `data/interactions.csv`, and **user-to-user collaborative filtering**.
- **Admin Dashboard (`/manage/`) & SQLite Viewer (`/db/`)**:
  - Create, edit, and delete events (with optional uploaded cover image or automatic default image), themes (renaming/deleting updates tagged events automatically), users, and interactions.
  - Inspect all 4 SQLite tables directly in the browser with search and pagination.

---

## Manual Setup (Optional)

If you prefer running every command manually instead of `start.bat` / `start.sh`:

```bash
# 1. Create and activate a virtual environment
python -m venv .venv
# Windows PowerShell: .venv\Scripts\Activate.ps1
# Windows CMD       : .venv\Scripts\activate.bat
# macOS / Linux     : source .venv/bin/activate

# 2. Install dependencies
pip install -r requirements.txt

# 3. Initialize database, seed data, and prepare AI model
python manage.py migrate
python manage.py bootstrap_app

# 4. Run the web server
python manage.py runserver 127.0.0.1:8000
```

Then open `http://127.0.0.1:8000/` in your browser.

---

## Useful Commands & Troubleshooting

- **Retrain the AI recommender manually**:
  ```bash
  .venv\Scripts\python.exe manage.py train_recommender
  ```
- **Re-import / normalize sample events from `data/sample.xlsx`**:
  ```bash
  .venv\Scripts\python.exe manage.py import_events --clean
  ```
- **Reset everything cleanly from scratch**:
  1. Stop the running server (`Ctrl+C`).
  2. Delete `db.sqlite3` and `ml_artifacts/recommender_model.joblib`.
  3. Re-run `start.bat` (or `./start.sh`) — it recreates the database, default accounts, 217 sample events, and trained model automatically.
- **Port 8000 already in use**: `start.bat` and `start.sh` automatically check ports `8000`, `8001`, `8002`, and `8080` and pick the first free port.
- **Python command not recognized on Windows after manual install**: Make sure you checked **"Add python.exe to PATH"** in the Python installer, then open a new terminal and run `start.bat`.

---

## Project Structure

```text
PulseEvents/
├── start.bat                  # One-click Windows setup & launch script (7 steps)
├── start.sh                   # macOS / Linux setup & launch script (7 steps)
├── requirements.txt           # Python dependencies
├── README.md                  # This guide
├── manage.py                  # Django CLI entrypoint
├── db.sqlite3                 # Minimal 4-table SQLite database (auto-created)
├── data/
│   ├── sample.xlsx            # Source event catalog
│   ├── courses.csv            # Topic affinity training data
│   └── interactions.csv       # Historical learning signals for topic affinity
├── media/                     # Uploaded event images
├── ml_artifacts/              # Saved Scikit-Learn model bundle
├── pulseevents/               # Django settings & root URL routing
└── events/                    # Models, auth, views, ML trainer/recommender, templates, commands
```
