#!/usr/bin/env python3
"""Teams organisers whose recordings mom-graph imports, from the shell.
The same list is on the web app's Pentadbir page.

    PY=/AI-DATA/venvs/mom-env/bin/python
    $PY scripts/28-teams-source.py add m.muslim@ptptn.gov.my --owner muslim
    $PY scripts/28-teams-source.py list
    $PY scripts/28-teams-source.py remove m.muslim@ptptn.gov.my

--owner is the web-app username that will own the imported meetings.
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from server import db  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("add")
    p.add_argument("upn")
    p.add_argument("--owner", required=True)
    p = sub.add_parser("remove")
    p.add_argument("upn")
    sub.add_parser("list")
    args = parser.parse_args()
    db.init()

    with db.connect() as conn:
        if args.cmd == "add":
            owner = conn.execute("SELECT id FROM users WHERE username = ? AND active = 1",
                                 (args.owner.lower(),)).fetchone()
            if not owner:
                sys.exit(f"no active user {args.owner!r}; create it with scripts/26-mom-user.py")
            try:
                conn.execute("INSERT INTO teams_sources (upn, owner, created) VALUES (?, ?, ?)",
                             (args.upn.strip().lower(), owner["id"], db.now()))
            except sqlite3.IntegrityError:
                sys.exit(f"{args.upn} is already listed")
            db.audit(conn, "shell", "tambah penganjur Teams", detail=args.upn.lower())
            print(f"added {args.upn}; mom-graph checks it within 5 minutes")
        elif args.cmd == "remove":
            cur = conn.execute("DELETE FROM teams_sources WHERE upn = ?", (args.upn.strip().lower(),))
            if not cur.rowcount:
                sys.exit(f"{args.upn} is not listed")
            db.audit(conn, "shell", "buang penganjur Teams", detail=args.upn.lower())
            print(f"removed {args.upn}; meetings already imported stay")
        else:
            rows = conn.execute("SELECT s.upn, u.username, s.active, s.checked, s.error, "
                                "(SELECT COUNT(*) FROM teams_imports i WHERE i.source = s.id) AS n "
                                "FROM teams_sources s JOIN users u ON u.id = s.owner ORDER BY s.upn")
            for r in rows:
                state = "aktif" if r["active"] else "dihentikan"
                print(f"{r['upn']:<36} owner={r['username']:<14} {state:<10} imported={r['n']:<3} "
                      f"checked={r['checked'] or '-'} {r['error'][:80]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
