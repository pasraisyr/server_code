"""Password hashing, JWT issuing/verification and the authorization dependencies.

The department boundary is enforced here and in SQL: every handler that touches documents,
chunks, queries or curated answers resolves the caller's department ids through
``dept_scope`` and passes them into the statement. Nothing is filtered in the frontend.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from typing import Annotated, Any

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from passlib.context import CryptContext

from . import db
from .config import settings

ROLES = ("viewer", "editor", "admin")
_ROLE_RANK = {role: i for i, role in enumerate(ROLES)}

_pwd = CryptContext(
    schemes=["argon2"],
    deprecated="auto",
    argon2__type="ID",
    argon2__memory_cost=65536,
    argon2__time_cost=3,
    argon2__parallelism=4,
)

_bearer = HTTPBearer(auto_error=False)


def hash_password(password: str) -> str:
    return _pwd.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return _pwd.verify(password, password_hash)
    except ValueError:
        return False


@dataclass(slots=True)
class CurrentUser:
    id: int
    username: str
    full_name: str
    role: str
    dept_ids: list[int]

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"

    @property
    def is_editor(self) -> bool:
        return _ROLE_RANK[self.role] >= _ROLE_RANK["editor"]

    def has_role(self, minimum: str) -> bool:
        return _ROLE_RANK[self.role] >= _ROLE_RANK[minimum]


def create_access_token(user_id: int, role: str, dept_ids: list[int]) -> tuple[str, int]:
    """Return ``(token, expires_in_seconds)``."""
    ttl = dt.timedelta(hours=settings.jwt_ttl_hours)
    now = dt.datetime.now(dt.timezone.utc)
    payload: dict[str, Any] = {
        "sub": str(user_id),
        "role": role,
        "depts": dept_ids,
        "iat": int(now.timestamp()),
        "exp": int((now + ttl).timestamp()),
    }
    token = jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)
    return token, int(ttl.total_seconds())


def decode_access_token(token: str) -> dict[str, Any]:
    try:
        return jwt.decode(token, settings.jwt_secret, algorithms=[settings.jwt_algorithm])
    except jwt.PyJWTError as exc:  # expired, bad signature, malformed
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"Invalid or expired token: {exc}",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc


async def load_user(user_id: int) -> CurrentUser | None:
    """Read the user and its departments from the database (JWT claims are not trusted)."""
    row = await db.fetchrow(
        """
        SELECT u.id, u.username::text AS username, u.full_name, u.role, u.is_active,
               COALESCE(array_agg(ud.dept_id) FILTER (WHERE ud.dept_id IS NOT NULL), '{}')
                 AS dept_ids
        FROM users u
        LEFT JOIN user_departments ud ON ud.user_id = u.id
        WHERE u.id = $1
        GROUP BY u.id
        """,
        user_id,
    )
    if row is None or not row["is_active"]:
        return None
    return CurrentUser(
        id=row["id"],
        username=row["username"],
        full_name=row["full_name"],
        role=row["role"],
        dept_ids=sorted(row["dept_ids"]),
    )


async def current_user(
    creds: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> CurrentUser:
    if creds is None or not creds.credentials:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated",
            headers={"WWW-Authenticate": "Bearer"},
        )
    payload = decode_access_token(creds.credentials)
    try:
        user_id = int(payload["sub"])
    except (KeyError, TypeError, ValueError) as exc:
        raise HTTPException(status_code=401, detail="Malformed token subject") from exc
    user = await load_user(user_id)
    if user is None:
        raise HTTPException(status_code=401, detail="User is inactive or was removed")
    return user


CurrentUserDep = Annotated[CurrentUser, Depends(current_user)]


def require_role(minimum: str):
    """Dependency factory: caller must hold ``minimum`` or a higher role."""
    if minimum not in _ROLE_RANK:
        raise ValueError(f"unknown role {minimum!r}")

    async def _dep(user: CurrentUserDep) -> CurrentUser:
        if not user.has_role(minimum):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Requires role {minimum} or higher",
            )
        return user

    return _dep


EditorDep = Annotated[CurrentUser, Depends(require_role("editor"))]
AdminDep = Annotated[CurrentUser, Depends(require_role("admin"))]


async def all_active_dept_ids() -> list[int]:
    rows = await db.fetch("SELECT id FROM departments WHERE is_active ORDER BY id")
    return [r["id"] for r in rows]


async def dept_scope(user: CurrentUser) -> list[int]:
    """Department ids the user may read. Admins get every active department."""
    if user.is_admin:
        return await all_active_dept_ids()
    return list(user.dept_ids)


async def resolve_requested_depts(
    user: CurrentUser, requested: list[int] | None
) -> list[int]:
    """Intersect a requested department filter with what the user is allowed to see."""
    allowed = await dept_scope(user)
    if not requested:
        return allowed
    allowed_set = set(allowed)
    chosen = [d for d in requested if d in allowed_set]
    if not chosen:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="None of the requested departments are accessible to this user",
        )
    return chosen


async def require_dept_write(user: CurrentUser, dept_id: int) -> None:
    """Editors may write only inside their own departments; admins anywhere active."""
    allowed = await dept_scope(user)
    if dept_id not in allowed:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Department is outside this user's scope",
        )
