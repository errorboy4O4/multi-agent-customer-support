"""The API's settings, from the environment or .env (M6 plan, decisions 6-8; D13).

Every variable is in .env.example. The key and the database URL are never printed.
"""

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import cast, get_args

from dotenv import load_dotenv

from support.db.conversations import Architecture
from support.llm.config import ENV_FILE, ConfigError

DEFAULT_ORIGIN = "http://localhost:5173"  # Vite's dev server
MIN_KEY_LENGTH = 32


@dataclass(frozen=True)
class Caps:
    """Customer messages allowed in a rolling 24 hours (decision 7; enforced in Task 3)."""

    per_session: int = 20
    per_ip: int = 40
    total: int = 120


@dataclass(frozen=True)
class ApiSettings:
    database_url: str
    frontend_origin: str  # the only origin CORS allows
    architecture: Architecture  # the graph every demo conversation runs (decision 6)
    ip_hash_key: str
    caps: Caps = field(default_factory=Caps)


def load_api_settings(env_file: Path = ENV_FILE) -> ApiSettings:
    load_dotenv(env_file, override=False)
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise ConfigError("DATABASE_URL is not set: add it to .env (see .env.example)")
    architecture = os.environ.get("DEMO_ARCHITECTURE") or "router"
    if architecture not in get_args(Architecture):
        raise ConfigError(f"DEMO_ARCHITECTURE must be one of {get_args(Architecture)}")
    key = os.environ.get("IP_HASH_KEY") or ""
    if len(key) < MIN_KEY_LENGTH:
        raise ConfigError(
            f"IP_HASH_KEY must be set to a random string of at least {MIN_KEY_LENGTH}"
            " characters (see .env.example)"
        )
    return ApiSettings(
        database_url=url,
        frontend_origin=os.environ.get("FRONTEND_ORIGIN") or DEFAULT_ORIGIN,
        architecture=cast(Architecture, architecture),  # checked above
        ip_hash_key=key,
    )
