"""The FastAPI app (M6 plan, Task 2): CORS, the routes and the error handlers.

With DEMO_RESEED=1 (the deployed demo only, D13), startup applies any new migrations and
reseeds the store before the first request, so every cold start begins from the seed.
The log schema is kept: the caps count from it. The same flag turns off the interactive
docs (/docs, /redoc, /openapi.json) there: they list every route, staff ones included.
frontend/openapi.json is written from app.openapi(), which works either way.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import psycopg
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from support.api import customer, staff, staff_auth
from support.api.settings import ApiSettings
from support.auth.google import KeyLookup
from support.auth.google import google_keys as _google_keys
from support.db.connection import connect
from support.db.migrate import apply_migrations
from support.db.reset import reset_store
from support.llm.client import ChatClient

# A larger body gets a 413 before it is read, so a stranger can't fill the server's memory. The
# longest allowed message is about 12 KB, when JSON escapes every character.
MAX_BODY_BYTES = 64 * 1024
DATABASE_DOWN = "The database isn't answering yet. Try again in a minute."


def create_app(
    settings: ApiSettings, client: ChatClient, *, google_keys: KeyLookup | None = None
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        if settings.reseed_on_startup:
            with connect(settings.database_url) as conn:
                apply_migrations(conn)
                reset_store(conn)
        yield

    docs = not settings.reseed_on_startup  # off on the deployed demo (audit, 21 Dec 2026)
    app = FastAPI(
        title="Neel Dhaga support API",
        version="1.0.0",
        lifespan=lifespan,
        docs_url="/docs" if docs else None,
        redoc_url="/redoc" if docs else None,
        openapi_url="/openapi.json" if docs else None,
        max_body_size=MAX_BODY_BYTES,
    )
    app.state.settings = settings
    app.state.client = client
    # Google's published keys, for checking staff sign-ins (M8; D22). Tests pass their own.
    app.state.google_keys = google_keys or _google_keys()
    app.add_middleware(
        CORSMiddleware,  # only the frontend may call the API from a browser (D13)
        allow_origins=[settings.frontend_origin],
        allow_methods=["GET", "POST"],
        allow_headers=["Content-Type", "X-Session-Token", "X-Staff-Token"],
    )
    app.include_router(customer.router, prefix="/api")
    app.include_router(staff_auth.router, prefix="/api")
    app.include_router(staff.router, prefix="/api")

    @app.exception_handler(RequestValidationError)
    def _invalid(request: Request, exc: RequestValidationError) -> JSONResponse:
        # FastAPI's default echoes the input: a lone surrogate in it can't be encoded (a
        # 500), and the customer's text has no reason to come back.
        errors = [{"loc": list(e["loc"]), "msg": e["msg"], "type": e["type"]} for e in exc.errors()]
        return JSONResponse({"detail": errors}, status_code=422)

    @app.exception_handler(psycopg.OperationalError)
    def _database_down(request: Request, exc: psycopg.OperationalError) -> JSONResponse:
        # A fixed message: psycopg's own names the host, and may carry more.
        return JSONResponse({"detail": DATABASE_DOWN}, status_code=503)

    return app
