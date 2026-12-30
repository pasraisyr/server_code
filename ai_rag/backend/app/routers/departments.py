"""Department CRUD.

The department list is the one place where every authenticated user needs *some* view of
the table, because the Ask and Library screens render department pickers from it. The
boundary is still drawn in SQL: a non-admin sees only the rows in ``dept_scope`` — the
predicate ``$1::bool OR d.id = ANY($2::int[])`` is passed to Postgres rather than filtering
the result set in Python. Admins deliberately also see deactivated departments, since
reactivating one is only possible if it is visible.
"""

from __future__ import annotations

import asyncpg
from fastapi import APIRouter, HTTPException, status

from .. import db, schemas, security

router = APIRouter(prefix="/departments", tags=["departments"])

_COUNTS = """
    (SELECT count(*) FROM documents doc
      WHERE doc.dept_id = d.id AND doc.deleted_at IS NULL)::int AS document_count,
    (SELECT count(*) FROM user_departments ud
       JOIN users u ON u.id = ud.user_id
      WHERE ud.dept_id = d.id AND u.is_active)::int AS user_count
"""

_LIST_SQL = f"""
SELECT d.id, d.code, d.name, d.is_active, {_COUNTS}
FROM departments d
WHERE ($1::bool OR d.id = ANY($2::int[]))
ORDER BY d.code
"""

_ONE_SQL = f"""
SELECT d.id, d.code, d.name, d.is_active, {_COUNTS}
FROM departments d
WHERE d.id = $1
"""


def _out(row: asyncpg.Record) -> schemas.DepartmentOut:
    return schemas.DepartmentOut(
        id=row["id"],
        code=row["code"],
        name=row["name"],
        is_active=row["is_active"],
        document_count=row["document_count"],
        user_count=row["user_count"],
    )


@router.get("", response_model=list[schemas.DepartmentOut])
async def list_departments(user: security.CurrentUserDep) -> list[schemas.DepartmentOut]:
    scope = await security.dept_scope(user)
    rows = await db.fetch(_LIST_SQL, user.is_admin, scope)
    return [_out(r) for r in rows]


@router.post("", response_model=schemas.DepartmentOut, status_code=status.HTTP_201_CREATED)
async def create_department(
    payload: schemas.DepartmentCreate, user: security.AdminDep
) -> schemas.DepartmentOut:
    code = payload.code.strip()
    try:
        new_id = await db.fetchval(
            "INSERT INTO departments (code, name) VALUES ($1, $2) RETURNING id",
            code,
            payload.name.strip(),
        )
    except asyncpg.UniqueViolationError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Department code {code!r} already exists",
        ) from exc
    row = await db.fetchrow(_ONE_SQL, new_id)
    assert row is not None  # just inserted in the same session
    return _out(row)


@router.patch("/{dept_id}", response_model=schemas.DepartmentOut)
async def update_department(
    dept_id: int, payload: schemas.DepartmentUpdate, user: security.AdminDep
) -> schemas.DepartmentOut:
    code = payload.code.strip() if payload.code is not None else None
    name = payload.name.strip() if payload.name is not None else None
    if code is None and name is None and payload.is_active is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="No fields to update"
        )
    try:
        updated = await db.fetchval(
            """
            UPDATE departments SET
              code = COALESCE($2, code),
              name = COALESCE($3, name),
              is_active = COALESCE($4, is_active)
            WHERE id = $1
            RETURNING id
            """,
            dept_id,
            code,
            name,
            payload.is_active,
        )
    except asyncpg.UniqueViolationError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Department code {code!r} already exists",
        ) from exc
    if updated is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Department not found")
    row = await db.fetchrow(_ONE_SQL, dept_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Department not found")
    return _out(row)
