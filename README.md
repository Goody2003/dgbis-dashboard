# University DGBI System

A data governance and business intelligence prototype for a university. Five
offices keep their own records with no shared student or staff ID; the ETL
validates those records, links each person's records into one trusted master
record, and loads a governed PostgreSQL warehouse. A Streamlit dashboard shows
each office only the data its database role is allowed to read.

## Setup

Install PostgreSQL 16 and Python 3.11+ first.

- **macOS:** `brew install postgresql@16 && brew services start postgresql@16`
- **Windows:** the installer from postgresql.org (it sets the `postgres`
  password you put in `.env` as `PG_ADMIN_PASSWORD`) and Python from
  python.org (tick "Add python.exe to PATH").

Then, in the project folder:

| Step | macOS | Windows (PowerShell or Command Prompt) |
|---|---|---|
| Create the environment | `python3 -m venv .venv` | `py -m venv .venv` |
| Install packages | `.venv/bin/pip install -r requirements.txt` | `.venv\Scripts\pip install -r requirements.txt` |
| Configure | `cp .env.example .env` | `copy .env.example .env` |
| Build the database | `.venv/bin/python setup_db.py` | `.venv\Scripts\python setup_db.py` |
| Start the dashboard | `.venv/bin/streamlit run etl/dashboard_app.py` | `.venv\Scripts\streamlit run etl/dashboard_app.py` |

Fill in every password in `.env` before building the database. The setup
script creates the database if it doesn't exist and finds `psql` itself (on
Windows it looks in `C:\Program Files\PostgreSQL`).

Sign in with any demo account from `sql/dgbi_auth_setup.sql`
(e.g. `mgt.amara.okafor1@masters.edu.ng`, role University Management,
password `Demo@12345`).

## Day to day

On Windows, write `venv\Scripts\python` where these say `.venv/bin/python`.

| Task | Command |
|---|---|
| Re-run the warehouse load (applies Match Review decisions) | `.venv/bin/python setup_db.py --load` |
| Rebuild everything from scratch (wipes data and decisions) | `.venv/bin/python setup_db.py` |
| Check the record-matching rules | `.venv/bin/python etl/test_matching.py` |

## Roles and what they can do

| Role | Sees | Can change |
|---|---|---|
| Registry | Students, admissions, enrolment | — |
| Bursary | Payments, plus each payer's name and matric number | — |
| HR | Staff and salaries | — |
| Exams Office | Results, plus each student's name and matric number | — |
| Research Office | Research outputs, plus each author's name, number and rank | — |
| University Management | Everything, including data quality and the audit log | Match Review decisions; dashboard accounts (User Management) |

Access is enforced by PostgreSQL grants (down to individual columns), not
just by which pages the dashboard shows; Governance → Access Control reads
them live. Every role can export its reports as CSV, Excel or PDF; every
export is recorded in the audit log.

Accounts: change your password under Settings → Account. Management can
create accounts, change roles, disable accounts and issue temporary
passwords under Governance → User Management. Five wrong passwords lock an
email for 15 minutes; sessions end after 30 idle minutes or 8 hours, and
"Log out" signs the account out on every device.

## What's where

| Path | Purpose |
|---|---|
| `sql/01_create_source_tables.sql` | The five offices' legacy systems (`src_*`) |
| `sql/02_create_warehouse_tables.sql` | Master/fact tables plus load tracking (`etl_run`), data-quality issues (`dq_issue`) and matching (`mdm_match_review`, `mdm_match_decision`) |
| `sql/03_create_roles_and_grants.sql` | One database role per office and what each may read |
| `sql/dgbi_auth_setup.sql` | Dashboard accounts and the login functions (password hashes are never readable by dashboard roles) |
| `etl/generate_synthetic_data.py` | Fills the source systems with realistic, deliberately messy data |
| `etl/load_warehouse.py` | Validates, links records and loads the warehouse; see its docstring for the matching rules |
| `etl/dashboard_app.py` | The dashboard |
| `etl/db.py` | Database settings, read from `.env` |
| `.streamlit/config.toml` | Server hardening: no error details in the browser, no unaudited table downloads |
| `setup_db.py` | Builds or rebuilds the database (works on macOS, Linux and Windows) |
| `data_dictionary.md` | Every warehouse column, its meaning and owner |
