"""Login, self-service identity and password change.

Two invariants live here:

* A failed login returns the *same* 401 detail whether the username exists or not, and an
  unknown username still pays for one Argon2 verification against a throw-away hash, so
  response time does not disclose account existence either.
* Argon2 with a 64 MiB memory cost takes ~100 ms of pure CPU. Hashing and verification are
  therefore pushed onto a worker thread; doing them inline would stall the event loop for
  every other request in flight.

``user_query`` and ``user_out`` are shared with ``routers/admin.py`` so the shape of a
``UserOut`` (in particular its department list) is defined exactly once.
"""

from __future__ import annotations

from typing import Any

import asyncpg
from anyio import to_thread
from fastapi import APIRouter, HTTPException, Response, status

from .. import db, schemas, security

router = APIRouter(prefix="/auth", tags=["auth"])

_INVALID_CREDENTIALS = "Invalid username or password"

_USER_COLUMNS = """
    u.id, u.username::text AS username, u.full_name, u.email::text AS email,
    u.role, u.is_active, u.created_at, u.last_login_at,
    COALESCE(array_agg(ud.dept_id ORDER BY ud.dept_id)
             FILTER (WHERE ud.dept_id IS NOT NULL), '{}') AS dept_ids
"""


def user_query(where: str = "", order: str = "u.username") -> str:
    """Build the canonical ``UserOut`` projection. ``where`` never contains user input."""
    clause = f" WHERE {where}" if where else ""
    return (
        f"SELECT {_USER_COLUMNS} FROM users u"
        " LEFT JOIN user_departments ud ON ud.user_id = u.id"
        f"{clause} GROUP BY u.id ORDER BY {order}"
    )


def user_out(row: asyncpg.Record | dict[str, Any]) -> schemas.UserOut:
    return schemas.UserOut(
        id=row["id"],
        username=row["username"],
        full_name=row["full_name"],
        email=row["email"],
        role=row["role"],
        is_active=row["is_active"],
        dept_ids=list(row["dept_ids"]),
        created_at=row["created_at"],
        last_login_at=row["last_login_at"],
    )


_LOGIN_SQL = """
SELECT u.id, u.username::text AS username, u.full_name, u.email::text AS email,
       u.role, u.is_active, u.created_at, u.last_login_at, u.password_hash,
       COALESCE(array_agg(ud.dept_id ORDER BY ud.dept_id)
                FILTER (WHERE ud.dept_id IS NOT NULL), '{}') AS dept_ids
FROM users u
LEFT JOIN user_departments ud ON ud.user_id = u.id
-- ``username`` is citext: the parameter is bound as text and cast, so asyncpg never has
-- to encode an extension type and the comparison stays case-insensitive
WHERE u.username = ($1::text)::citext
GROUP BY u.id
"""

# Cached on first miss rather than at import time: an Argon2 hash costs 64 MiB and ~100 ms,
# which is not something to pay during application start-up.
_dummy_hash: str | None = None


async def _verify(password: str, password_hash: str) -> bool:
    return await to_thread.run_sync(security.verify_password, password, password_hash)


async def _burn_verification(password: str) -> None:
    """Spend one verification on a dummy hash so unknown usernames cost the same."""
    global _dummy_hash
    if _dummy_hash is None:
        _dummy_hash = await to_thread.run_sync(
            security.hash_password, "argon2-timing-equalisation-placeholder"
        )
    await _verify(password, _dummy_hash)


@router.post("/login", response_model=schemas.LoginResponse)
async def login(payload: schemas.LoginRequest) -> schemas.LoginResponse:
    row = await db.fetchrow(_LOGIN_SQL, payload.username.strip())
    if row is None:
        await _burn_verification(payload.password)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=_INVALID_CREDENTIALS,
            headers={"WWW-Authenticate": "Bearer"},
        )
    if not await _verify(payload.password, row["password_hash"]):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=_INVALID_CREDENTIALS,
            headers={"WWW-Authenticate": "Bearer"},
        )
    if not row["is_active"]:
        # The caller has already proven knowledge of the password, so naming the real
        # reason leaks nothing further and saves a support call.
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="This account is disabled; contact an administrator",
            headers={"WWW-Authenticate": "Bearer"},
        )

    dept_ids = list(row["dept_ids"])
    token, expires_in = security.create_access_token(row["id"], row["role"], dept_ids)
    updated = await db.fetchrow(
        "UPDATE users SET last_login_at = now() WHERE id = $1 RETURNING last_login_at",
        row["id"],
    )
    user = user_out(row)
    if updated is not None:
        user.last_login_at = updated["last_login_at"]
    return schemas.LoginResponse(access_token=token, expires_in=expires_in, user=user)


@router.get("/me", response_model=schemas.UserOut)
async def me(user: security.CurrentUserDep) -> schemas.UserOut:
    row = await db.fetchrow(user_query("u.id = $1"), user.id)
    if row is None:  # deleted between authentication and this statement
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User not found")
    return user_out(row)


@router.post("/change-password", status_code=status.HTTP_204_NO_CONTENT)
async def change_password(
    payload: schemas.ChangePasswordRequest, user: security.CurrentUserDep
) -> Response:
    current_hash = await db.fetchval("SELECT password_hash FROM users WHERE id = $1", user.id)
    if current_hash is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User not found")
    if not await _verify(payload.current_password, current_hash):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Current password is incorrect"
        )
    if payload.new_password == payload.current_password:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="New password must differ from the current password",
        )
    new_hash = await to_thread.run_sync(security.hash_password, payload.new_password)
    await db.execute("UPDATE users SET password_hash = $1 WHERE id = $2", new_hash, user.id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
