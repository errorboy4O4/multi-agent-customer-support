"""The API's settings, from the environment or .env (M6 plan, decisions 6-8; D13).

Every variable is in .env.example. The key and the database URL are never printed.
"""

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import cast, get_args

from dotenv import load_dotenv

from support.auth.staff import parse_allowlist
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
    # New sessions in a rolling 24 hours (M7 decision 5): each writes a log row that
    # survives reseeds, and Neon's free plan has 1 GB. Design limits, not measurements.
    sessions_per_ip: int = 20
    sessions_total: int = 300


@dataclass(frozen=True)
class ApiSettings:
    database_url: str
    frontend_origin: str  # the only origin CORS allows
    architecture: Architecture  # the graph every demo conversation runs (decision 6)
    ip_hash_key: str
    google_client_id: str  # the staff sign-in's OAuth client (M8; D22); public, not a secret
    staff_emails: frozenset[str]  # STAFF_EMAILS, lowercased: who may sign in as staff
    caps: Caps = field(default_factory=Caps)
    reseed_on_startup: bool = False  # DEMO_RESEED=1: migrate and reseed on start (D13)
    trusted_proxy_hops: int = 0  # TRUSTED_PROXY_HOPS: proxies in front (M7 decision 4)
    # PROXY_DIAGNOSTIC=1: log the proxy headers' shape per new session, hashed (M9; D23).
    # Off by default; on only for one short checking window.
    proxy_diagnostic: bool = False
    # TRUST_CF_CONNECTING_IP=1: the caps count Cloudflare's CF-Connecting-IP (D24). Only
    # where Cloudflare is always in front (render.yaml); anywhere else a visitor could set it.
    trust_cf_connecting_ip: bool = False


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
    client_id = (os.environ.get("GOOGLE_CLIENT_ID") or "").strip()
    if not client_id:
        raise ConfigError("GOOGLE_CLIENT_ID is not set: add it to .env (see .env.example)")
    staff = parse_allowlist(os.environ.get("STAFF_EMAILS") or "")
    if not staff:
        raise ConfigError("STAFF_EMAILS must list at least one staff email (see .env.example)")
    hops = os.environ.get("TRUSTED_PROXY_HOPS") or "0"
    if not hops.isdigit():
        raise ConfigError("TRUSTED_PROXY_HOPS must be a whole number, 0 or more")
    trust_cf = os.environ.get("TRUST_CF_CONNECTING_IP") or "0"
    if trust_cf not in ("0", "1"):
        raise ConfigError("TRUST_CF_CONNECTING_IP must be 0 or 1")
    return ApiSettings(
        database_url=url,
        frontend_origin=os.environ.get("FRONTEND_ORIGIN") or DEFAULT_ORIGIN,
        architecture=cast(Architecture, architecture),  # checked above
        ip_hash_key=key,
        google_client_id=client_id,
        staff_emails=staff,
        reseed_on_startup=os.environ.get("DEMO_RESEED") == "1",
        trusted_proxy_hops=int(hops),
        proxy_diagnostic=os.environ.get("PROXY_DIAGNOSTIC") == "1",
        trust_cf_connecting_ip=trust_cf == "1",
    )
