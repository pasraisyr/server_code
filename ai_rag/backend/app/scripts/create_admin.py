"""Create (or repair) an administrator account.

``005_seed.sql`` deliberately seeds no users: the password must be hashed by the very same
passlib context the login endpoint verifies against, so the first account is created here
instead of in SQL. The command is idempotent — re-running it with a new password rotates
the credentials of an existing username rather than failing on the unique index, which is
what an operator locked out of the box actually needs.

Usage (from ``/opt/rag/backend``)::

    python -m app.scripts.create_admin --username admin \\
        --full-name "Nama Penuh" --password '********' [--dept UMUM ...]
"""

from __future__ import annotations

import argparse
import asyncio
import sys

from .. import db, security

MIN_PASSWORD_LENGTH = 8

# ``username``/``email`` are citext: asyncpg cannot encode that extension type, and a plain
# text parameter would make Postgres resolve ``citext = text`` case-sensitively, so both are
# bound as text and cast explicitly.
_UPSERT_USER = """
INSERT INTO users (username, full_name, email, password_hash, role, is_active)
VALUES (($1::text)::citext, $2, ($3::text)::citext, $4, $5, true)
ON CONFLICT (username) DO UPDATE SET
    full_name     = EXCLUDED.full_name,
    email         = COALESCE(EXCLUDED.email, users.email),
    password_hash = EXCLUDED.password_hash,
    role          = EXCLUDED.role,
    is_active     = true
RETURNING id, (xmax::text::bigint = 0) AS inserted
"""


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.scripts.create_admin",
        description="Create or update a RAG user account (default role: admin).",
    )
    parser.add_argument("--username", required=True, help="login name (case-insensitive)")
    parser.add_argument("--full-name", required=True, help="display name")
    parser.add_argument("--password", required=True, help="plaintext password, min 8 characters")
    parser.add_argument("--email", default=None, help="optional e-mail address")
    parser.add_argument(
        "--role",
        default="admin",
        choices=list(security.ROLES),
        help="role to grant (default: admin)",
    )
    parser.add_argument(
        "--dept",
        action="append",
        default=[],
        metavar="CODE",
        help="department code to attach; repeatable. Default: every active department.",
    )
    parser.add_argument(
        "--all-depts",
        action="store_true",
        help="attach every active department, ignoring --dept",
    )
    return parser


async def resolve_dept_ids(codes: list[str], all_depts: bool) -> list[tuple[int, str]]:
    """Return ``[(id, code)]`` for the requested codes, or every active department."""
    if all_depts or not codes:
        rows = await db.fetch("SELECT id, code FROM departments WHERE is_active ORDER BY code")
        if not rows:
            raise SystemExit("no active departments exist; apply 005_seed.sql first")
        return [(r["id"], r["code"]) for r in rows]

    wanted = [c.strip() for c in codes if c.strip()]
    rows = await db.fetch(
        "SELECT id, code FROM departments WHERE is_active AND code = ANY($1::text[]) ORDER BY code",
        wanted,
    )
    found = {r["code"].casefold() for r in rows}
    missing = sorted({c for c in wanted if c.casefold() not in found})
    if missing:
        raise SystemExit(f"unknown or inactive department code(s): {', '.join(missing)}")
    return [(r["id"], r["code"]) for r in rows]


async def run(args: argparse.Namespace) -> int:
    password: str = args.password
    if not password.strip():
        print("error: password must not be empty", file=sys.stderr)
        return 2
    if len(password) < MIN_PASSWORD_LENGTH:
        print(
            f"error: password must be at least {MIN_PASSWORD_LENGTH} characters",
            file=sys.stderr,
        )
        return 2

    username = args.username.strip()
    if not username:
        print("error: username must not be empty", file=sys.stderr)
        return 2

    password_hash = security.hash_password(password)

    await db.create_pool()
    try:
        depts = await resolve_dept_ids(args.dept, args.all_depts)
        async with db.transaction() as conn:
            row = await conn.fetchrow(
                _UPSERT_USER,
                username,
                args.full_name.strip(),
                (args.email or "").strip() or None,
                password_hash,
                args.role,
            )
            if row is None:  # pragma: no cover - RETURNING always yields a row here
                raise SystemExit("failed to create or update the user")
            user_id = int(row["id"])
            created = bool(row["inserted"])
            await conn.executemany(
                """
                INSERT INTO user_departments (user_id, dept_id)
                VALUES ($1, $2)
                ON CONFLICT DO NOTHING
                """,
                [(user_id, dept_id) for dept_id, _code in depts],
            )
            attached = await conn.fetch(
                """
                SELECT d.code
                FROM user_departments ud
                JOIN departments d ON d.id = ud.dept_id
                WHERE ud.user_id = $1
                ORDER BY d.code
                """,
                user_id,
            )
    finally:
        await db.close_pool()

    verb = "created" if created else "updated (password and role rotated)"
    print(f"user {verb}: id={user_id} username={username} role={args.role}")
    print("departments: " + (", ".join(r["code"] for r in attached) or "(none)"))
    return 0


def main() -> None:
    args = build_parser().parse_args()
    raise SystemExit(asyncio.run(run(args)))


if __name__ == "__main__":
    main()
