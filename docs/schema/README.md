# Database schema reference (AI Calling SaaS)

Run order / dependency order: 01 -> 02 -> 03 -> 04 -> 05 -> 06 -> 07

These files are the design reference. Give them to your coding agent and ask it to
implement them as SQLAlchemy models + Alembic migrations (do not run them by hand).
Place this folder at docs/schema/ in your project.

Conventions: uuid PKs, org_id on every tenant table, timestamptz, money in paise,
Row-Level Security by org_id, citext/pgcrypto/vector extensions required.
