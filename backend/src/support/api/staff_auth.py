"""Staff sign-in: login, me and logout (M8 plan, Task 2; D22).

Login is the one staff route that takes no staff token. It trusts nothing the browser
says: the Google ID token is verified here, then the verified email is checked against
STAFF_EMAILS, and only then is a staff token issued.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Request

from support.api.deps import Conn, Settings, StaffEmail
from support.api.models import StaffLogin, StaffMe, StaffSession
from support.auth.google import KeyLookup, KeysUnavailable, TokenError, verify_id_token
from support.auth.staff import end_staff_session, is_staff, start_staff_session

router = APIRouter(prefix="/staff")

NOT_A_GOOGLE_TOKEN = "Google sign-in didn't work. Try again."
NOT_STAFF = "This Google account isn't on the staff list."
GOOGLE_UNAVAILABLE = "Google sign-in can't be checked right now. Try again in a minute."


def _google_keys(request: Request) -> KeyLookup:
    return request.app.state.google_keys


@router.post(
    "/login",
    responses={
        401: {"description": NOT_A_GOOGLE_TOKEN},
        403: {"description": NOT_STAFF},
        503: {"description": GOOGLE_UNAVAILABLE},
    },
)
def login(
    body: StaffLogin,
    conn: Conn,
    settings: Settings,
    keys: Annotated[KeyLookup, Depends(_google_keys)],
) -> StaffSession:
    try:
        identity = verify_id_token(
            body.credential, client_id=settings.google_client_id, key_for=keys
        )
    except KeysUnavailable:
        raise HTTPException(503, GOOGLE_UNAVAILABLE) from None
    except TokenError:
        raise HTTPException(401, NOT_A_GOOGLE_TOKEN) from None
    if not identity.email_verified or not is_staff(identity.email, settings.staff_emails):
        raise HTTPException(403, NOT_STAFF)
    email = identity.email.strip().lower()
    return StaffSession(token=start_staff_session(conn, email), email=email)


@router.get("/me")
def me(email: StaffEmail) -> StaffMe:
    return StaffMe(email=email)


@router.post("/logout")
def logout(
    email: StaffEmail, conn: Conn, x_staff_token: Annotated[str | None, Header()] = None
) -> StaffMe:
    if x_staff_token:  # always set: StaffEmail has already checked it
        end_staff_session(conn, x_staff_token)
    return StaffMe(email=email)
