"""Every staff route needs a staff token (M8 plan, Task 3; D22).

The routes are read from the app's own OpenAPI schema (FastAPI 0.166 keeps included
routers nested, so `app.routes` doesn't list them), so a staff route added later without
the guard fails here rather than shipping open. A route hidden from the schema
(include_in_schema=False) would be missed; none is.
"""

import re

import pytest
from api_helpers import ORIGIN, start
from fastapi.testclient import TestClient

pytestmark = pytest.mark.db

OPEN = {"/api/staff/login"}  # the one staff route that takes no staff token


def staff_routes(api: TestClient) -> list[tuple[str, str]]:
    paths = api.get("/openapi.json").json()["paths"]
    return [
        (method.upper(), re.sub(r"\{\w+\}", "1", path))
        for path, operations in paths.items()
        if path.startswith("/api/staff") and path not in OPEN
        for method in operations
    ]


def test_every_staff_route_needs_a_staff_token(api: TestClient) -> None:
    routes = staff_routes(api)
    # refunds, approve, reject, handoffs, a transcript, me, logout: it can't pass empty.
    assert len(routes) >= 7
    customer = start(api)["X-Session-Token"]
    for method, path in routes:
        for headers in ({}, {"X-Staff-Token": customer}, {"X-Staff-Token": "not-a-token"}):
            response = api.request(method, path, headers=headers)
            assert response.status_code == 401, (method, path, headers.keys())


def test_cors_preflight_allows_the_staff_header(api: TestClient) -> None:
    response = api.options(
        "/api/staff/me",
        headers={
            "Origin": ORIGIN,
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "x-staff-token",
        },
    )
    assert response.status_code == 200
    assert "x-staff-token" in response.headers["access-control-allow-headers"].lower()
