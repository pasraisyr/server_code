#!/usr/bin/env python3
"""Local MoM accounts, for the first admin and for resets from the shell.
Day-to-day user management is on the web app's Pentadbir page.

    PY=/AI-DATA/venvs/mom-env/bin/python
    $PY scripts/26-mom-user.py add ramizal --name "Ramizal" --admin   # prompts for the password
    $PY scripts/26-mom-user.py passwd ramizal
    $PY scripts/26-mom-user.py list
"""

from __future__ import annotations

import argparse
import getpass
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from server import auth, db  # noqa: E402


def ask_password() -> str:
    pw = getpass.getpass("Kata laluan (min. 10 aksara): ")
    if len(pw) < 10:
        sys.exit("terlalu pendek")
    if getpass.getpass("Ulang kata laluan: ") != pw:
        sys.exit("tidak sepadan")
    return pw


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("add")
    p.add_argument("username")
    p.add_argument("--name", required=True)
    p.add_argument("--admin", action="store_true")
    p = sub.add_parser("passwd")
    p.add_argument("username")
    sub.add_parser("list")
    args = parser.parse_args()

    db.init()
    with db.connect() as conn:
        if args.cmd == "list":
            for r in conn.execute("SELECT username, name, role, active FROM users ORDER BY id"):
                print(f"{r['username']:20} {r['role']:6} {'aktif' if r['active'] else 'nyahaktif':10} {r['name']}")
        elif args.cmd == "add":
            try:
                conn.execute("INSERT INTO users (username, name, pw, role, created) VALUES (?, ?, ?, ?, ?)",
                             (args.username.lower(), args.name, auth.hash_password(ask_password()),
                              "admin" if args.admin else "user", db.now()))
            except sqlite3.IntegrityError:
                sys.exit(f"{args.username} sudah wujud; guna 'passwd' untuk tukar kata laluan")
            db.audit(conn, "shell", "cipta pengguna", detail=args.username.lower())
            print(f"ditambah: {args.username.lower()}")
        elif args.cmd == "passwd":
            cur = conn.execute("UPDATE users SET pw = ?, active = 1 WHERE username = ?",
                               (auth.hash_password(ask_password()), args.username.lower()))
            if not cur.rowcount:
                sys.exit(f"tiada pengguna {args.username}")
            db.audit(conn, "shell", "kemas kini pengguna", detail=f"{args.username.lower()}: kata laluan")
            print("kata laluan ditukar")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
