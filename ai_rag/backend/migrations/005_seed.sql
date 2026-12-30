-- 005_seed.sql
--
-- The departments supplied at install time. One row is enough to make the
-- system usable; PTPTN's real divisions are added through the admin UI, and
-- deploy/install.sh may extend this list before first apply.
--
-- No user is seeded here on purpose: the first admin is created by
-- scripts/create_admin.py, so the password is hashed by exactly the same code
-- path the login endpoint verifies against, and no default credential ever
-- exists in a file.

INSERT INTO departments (code, name)
VALUES ('UMUM', 'Umum / General')
ON CONFLICT (code) DO NOTHING;
