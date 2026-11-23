"""


    python setup_db.py           full rebuild (wipes all data, including match decisions)
    python setup_db.py --load    re-run only the warehouse load (keeps source data + decisions)
"""

import glob
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parent
PY = sys.executable          # the venv's python when run as .venv/.../python setup_db.py


def run(*cmd, quiet=False):
    subprocess.run(cmd, check=True, cwd=ROOT,
                   stdout=subprocess.DEVNULL if quiet else None)


def find_psql() -> str:
    found = shutil.which("psql")
    if found:
        return found
    # The Windows installer doesn't add PostgreSQL to PATH.
    versions = glob.glob(r"C:\Program Files\PostgreSQL\*\bin\psql.exe")
    if versions:
        return max(versions, key=lambda p: int(Path(p).parent.parent.name.split(".")[0]))
    sys.exit("psql not found. Install PostgreSQL or add its bin folder to PATH.")


def main():
    sys.stdout.reconfigure(line_buffering=True)   # keep step labels in order with psql's output
    if not (ROOT / ".env").exists():
        sys.exit("No .env file. Copy .env.example to .env and fill it in.")
    if sys.argv[1:] == ["--load"]:
        run(PY, "etl/load_warehouse.py")
        return

    env = dotenv_values(ROOT / ".env")
    os.environ["PGPASSWORD"] = env["PG_ADMIN_PASSWORD"]
    os.environ["PGCLIENTENCODING"] = "UTF8"   # Windows consoles default to a legacy code page
    server = [find_psql(), "-h", env["PGHOST"], "-p", env["PGPORT"], "-U", env["PG_ADMIN_USER"]]
    psql = [*server, "-d", env["PGDATABASE"], "-v", "ON_ERROR_STOP=1", "-q"]

    db = env["PGDATABASE"]
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", db):
        sys.exit(f"PGDATABASE {db!r} must be a plain name (letters, digits, underscores).")
    exists = subprocess.run([*server, "-d", "postgres", "-tAc",
                             f"SELECT 1 FROM pg_database WHERE datname = '{db}'"],
                            check=True, capture_output=True, text=True).stdout.strip()
    if not exists:
        print(f"0/6 creating database {db}")
        run(*server, "-d", "postgres", "-c", f'CREATE DATABASE "{db}"')

    def var(name, key):
        return ["-v", f"{name}={env[key]}"]

    print("1/6 source tables");    run(*psql, "-f", "sql/01_create_source_tables.sql")
    print("2/6 warehouse tables"); run(*psql, "-f", "sql/02_create_warehouse_tables.sql")
    print("3/6 roles and grants")
    run(*psql, *var("registry_pw", "REGISTRY_ROLE_PASSWORD"), *var("bursary_pw", "BURSARY_ROLE_PASSWORD"),
        *var("hr_pw", "HR_ROLE_PASSWORD"), *var("exams_pw", "EXAMS_ROLE_PASSWORD"),
        *var("research_pw", "RESEARCH_ROLE_PASSWORD"), *var("management_pw", "MANAGEMENT_ROLE_PASSWORD"),
        "-f", "sql/03_create_roles_and_grants.sql")
    print("4/6 login accounts")
    run(*psql, *var("auth_pw", "DGBI_AUTH_ROLE_PASSWORD"), "-f", "sql/dgbi_auth_setup.sql", quiet=True)
    print("5/6 synthetic data");   run(PY, "etl/generate_synthetic_data.py")
    print("6/6 warehouse load");   run(PY, "etl/load_warehouse.py")


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as e:
        sys.exit(f"Setup stopped: {Path(e.cmd[0]).name} failed (exit code {e.returncode}).")
