"""
db.py

Database connection settings for the ETL scripts and the dashboard, read
from the environment (a .env file at the project root) instead of being
hard-coded in each script. Copy .env.example to .env to configure.
"""

import os
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import URL

load_dotenv(Path(__file__).resolve().parent.parent / ".env")


def env(name: str) -> str:
    value = os.getenv(name)
    if not value:
        raise RuntimeError(f"{name} is not set. Copy .env.example to .env and fill it in.")
    return value


def _url(username: str, password: str) -> URL:
    return URL.create(
        drivername="postgresql+psycopg2",
        username=username,
        password=password,
        host=os.getenv("PGHOST", "localhost"),
        port=int(os.getenv("PGPORT", "5432")),
        database=os.getenv("PGDATABASE", "university_dgbi"),
    )


def admin_url() -> URL:
    """The owner account the ETL loads the warehouse with."""
    return _url(env("PG_ADMIN_USER"), env("PG_ADMIN_PASSWORD"))


def role_url(db_role: str) -> URL:
    """A governed database role; its password is <ROLE>_PASSWORD, e.g.
    REGISTRY_ROLE_PASSWORD for registry_role."""
    return _url(db_role, env(f"{db_role.upper()}_PASSWORD"))
