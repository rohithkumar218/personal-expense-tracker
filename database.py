"""Database abstraction for SQLite (local/tests) and PostgreSQL (production)."""

from __future__ import annotations

import argparse
import os
import re
import shutil
import sqlite3
import sys
from contextlib import contextmanager
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from typing import Any, Iterator, Optional

try:
    import psycopg
    from psycopg.rows import dict_row
except ImportError:  # pragma: no cover
    psycopg = None
    dict_row = None

CATEGORIES: tuple[str, ...] = (
    "Food",
    "Travel",
    "Shopping",
    "Bills",
    "Entertainment",
    "Others",
)

DEFAULT_PROJECT_DIR = Path(__file__).resolve().parent
DEFAULT_DB_PATH = DEFAULT_PROJECT_DIR / "database" / "expenses.db"


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def parse_amount_to_paise(raw_amount: Any, *, allow_zero: bool = False) -> int:
    """Convert a numeric value or string into integer paise using Decimal."""
    if raw_amount is None or isinstance(raw_amount, bool):
        raise ValueError("Amount is required and must be a valid number.")

    text = str(raw_amount).strip()
    if not text:
        raise ValueError("Amount cannot be empty.")

    try:
        dec_val = Decimal(text)
    except InvalidOperation as exc:
        raise ValueError("Amount must be a valid decimal number.") from exc

    if not dec_val.is_finite():
        raise ValueError("Amount must be a finite number.")

    if allow_zero:
        if dec_val < Decimal("0"):
            raise ValueError("Amount cannot be negative.")
    elif dec_val <= Decimal("0"):
        raise ValueError("Amount must be greater than zero.")

    if "." in text:
        fractional = text.split(".", 1)[1]
        if len(fractional) > 2:
            raise ValueError("Amount cannot have more than 2 decimal places.")

    paise = int((dec_val * Decimal("100")).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    if not allow_zero and paise <= 0:
        raise ValueError("Amount must be greater than zero.")
    return paise


def paise_to_decimal(paise: int) -> Decimal:
    """Convert integer paise into a 2-decimal-place Decimal in rupees."""
    return (Decimal(int(paise)) / Decimal("100")).quantize(Decimal("0.01"))


def paise_to_number(paise: int) -> float:
    """Convert integer paise into a clean JSON-serializable numeric value."""
    return float(paise_to_decimal(paise))


def format_inr(paise: int, *, include_sign: bool = False) -> str:
    """Format integer paise as Indian Rupees string, e.g. ₹3,300 or -₹1,000."""
    dec = paise_to_decimal(abs(int(paise)))
    is_negative = int(paise) < 0
    if dec == dec.to_integral():
        formatted_num = f"{int(dec):,}"
    else:
        whole_part, frac_part = f"{dec:.2f}".split(".")
        formatted_num = f"{int(whole_part):,}.{frac_part}"

    if is_negative:
        return f"-₹{formatted_num}"
    if include_sign and int(paise) > 0:
        return f"+₹{formatted_num}"
    return f"₹{formatted_num}"


def is_postgres_dsn(db_target: Optional[str | os.PathLike[str]]) -> bool:
    """Return True when target is a PostgreSQL connection URL/DSN."""
    if not db_target:
        return False
    val = str(db_target).strip()
    return val.startswith("postgres://") or val.startswith("postgresql://")


def resolve_db_target(db_target: Optional[str | os.PathLike[str]] = None) -> str:
    """Resolve database target from explicit argument, DATABASE_URL, EXPENSE_TRACKER_DB, or default SQLite."""
    if db_target is not None and str(db_target).strip():
        return str(db_target).strip()
    env_db = os.environ.get("EXPENSE_TRACKER_DB", "").strip()
    if env_db:
        return env_db
    env_url = os.environ.get("DATABASE_URL", "").strip()
    if env_url:
        return env_url
    return str(DEFAULT_DB_PATH)


def resolve_db_path(db_path: Optional[str | os.PathLike[str]] = None) -> Path:
    """Resolve local SQLite file path and ensure parent directory exists."""
    resolved = resolve_db_target(db_path)
    if is_postgres_dsn(resolved):
        raise ValueError("resolve_db_path called with a PostgreSQL DSN.")
    target = Path(resolved)
    if str(target) != ":memory:":
        target.parent.mkdir(parents=True, exist_ok=True)
    return target


def _qmark_to_pg(sql: str) -> str:
    """Convert SQLite '?' placeholders to psycopg '%s' outside string literals."""
    out: list[str] = []
    in_quote = False
    i = 0
    while i < len(sql):
        ch = sql[i]
        if ch == "'":
            if in_quote and i + 1 < len(sql) and sql[i + 1] == "'":
                out.append("''")
                i += 2
                continue
            in_quote = not in_quote
            out.append(ch)
        elif ch == "?" and not in_quote:
            out.append("%s")
        else:
            out.append(ch)
        i += 1
    return "".join(out)


class DbCursor:
    """Unified cursor wrapper across sqlite3 and psycopg."""

    def __init__(self, raw_cursor: Any, *, is_pg: bool, last_inserted_id: Optional[int] = None) -> None:
        self._cur = raw_cursor
        self._is_pg = is_pg
        self._last_inserted_id = last_inserted_id

    @property
    def lastrowid(self) -> Optional[int]:
        if self._is_pg:
            return self._last_inserted_id
        return getattr(self._cur, "lastrowid", None)

    @property
    def rowcount(self) -> int:
        return int(getattr(self._cur, "rowcount", 0))

    def fetchone(self) -> Optional[dict[str, Any]]:
        row = self._cur.fetchone()
        if row is None:
            return None
        return dict(row)

    def fetchall(self) -> list[dict[str, Any]]:
        return [dict(r) for r in self._cur.fetchall()]


class DbConnection:
    """Unified connection wrapper supporting parameterized queries and transactions."""

    def __init__(self, raw_conn: Any, *, is_pg: bool) -> None:
        self._conn = raw_conn
        self.is_pg = is_pg

    def execute(self, sql: str, params: Any = ()) -> DbCursor:
        param_tuple = tuple(params) if isinstance(params, (list, tuple)) else ((params,) if params is not None else ())
        if not self.is_pg:
            cur = self._conn.execute(sql, param_tuple)
            return DbCursor(cur, is_pg=False)

        pg_sql = _qmark_to_pg(sql)
        stripped = pg_sql.strip().rstrip(";")
        inserted_id: Optional[int] = None
        if re.match(r"^\s*INSERT\s+INTO\s+", stripped, flags=re.IGNORECASE) and not re.search(
            r"\bRETURNING\b", stripped, flags=re.IGNORECASE
        ):
            cur = self._conn.execute(f"{stripped} RETURNING id", param_tuple)
            row = cur.fetchone()
            if row is not None:
                inserted_id = int(row["id"])
            return DbCursor(cur, is_pg=True, last_inserted_id=inserted_id)

        cur = self._conn.execute(pg_sql, param_tuple)
        return DbCursor(cur, is_pg=True)

    def executescript(self, script: str) -> None:
        if not self.is_pg:
            self._conn.executescript(script)
            return
        for stmt in script.split(";"):
            cleaned = stmt.strip()
            if cleaned:
                self._conn.execute(_qmark_to_pg(cleaned))

    def commit(self) -> None:
        self._conn.commit()

    def rollback(self) -> None:
        self._conn.rollback()

    def close(self) -> None:
        self._conn.close()


@contextmanager
def get_connection(db_target: Optional[str | os.PathLike[str]] = None) -> Iterator[DbConnection]:
    """Yield a managed database connection for either SQLite or PostgreSQL."""
    resolved = resolve_db_target(db_target)
    if is_postgres_dsn(resolved):
        if psycopg is None:
            raise RuntimeError("psycopg is required for PostgreSQL connections.")
        sslmode = os.environ.get("PGSSLMODE", "require") if "render.com" in resolved else os.environ.get("PGSSLMODE", "prefer")
        raw_pg = psycopg.connect(resolved, row_factory=dict_row, sslmode=sslmode, connect_timeout=10)
        wrapper = DbConnection(raw_pg, is_pg=True)
        try:
            yield wrapper
            wrapper.commit()
        except Exception:
            wrapper.rollback()
            raise
        finally:
            wrapper.close()
    else:
        path = resolve_db_path(resolved)
        raw_sq = sqlite3.connect(str(path), timeout=10.0)
        raw_sq.row_factory = sqlite3.Row
        raw_sq.execute("PRAGMA foreign_keys = ON;")
        wrapper = DbConnection(raw_sq, is_pg=False)
        try:
            yield wrapper
            wrapper.commit()
        except Exception:
            wrapper.rollback()
            raise
        finally:
            wrapper.close()


def _column_names(conn: DbConnection, table: str) -> set[str]:
    if conn.is_pg:
        rows = conn.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_name = ?",
            (table,),
        ).fetchall()
        return {r["column_name"] for r in rows}
    rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
    return {r["name"] for r in rows}


def backup_sqlite_database(db_path: str | os.PathLike[str], backup_dir: Optional[str | os.PathLike[str]] = None) -> Path:
    """Create a timestamped backup copy of a SQLite database file before migration."""
    source = resolve_db_path(db_path)
    if str(source) == ":memory:":
        raise ValueError("Cannot create a file backup of an in-memory database.")
    if not source.exists():
        raise FileNotFoundError(f"SQLite database not found at '{source}'.")

    dest_dir = Path(backup_dir) if backup_dir else source.parent / "backups"
    dest_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup_file = dest_dir / f"{source.stem}.backup.{stamp}{source.suffix}"
    shutil.copy2(source, backup_file)
    return backup_file


def assign_unassigned_records_to_user(
    db_target: Optional[str | os.PathLike[str]],
    target_email: str,
    *,
    create_backup: bool = True,
    backup_dir: Optional[str | os.PathLike[str]] = None,
) -> dict[str, Any]:
    """Explicitly and transactionally assign NULL user_id expenses and budgets to a verified user."""
    normalized_email = str(target_email or "").strip().lower()
    if not normalized_email:
        raise ValueError("Target account email is required for migration.")

    resolved = resolve_db_target(db_target)
    init_db(resolved)

    backup_path: Optional[str] = None
    if create_backup and not is_postgres_dsn(resolved) and str(resolved) != ":memory:":
        backup_path = str(backup_sqlite_database(resolved, backup_dir=backup_dir))

    with get_connection(resolved) as conn:
        try:
            if not conn.is_pg:
                conn.execute("BEGIN IMMEDIATE")
            user_row = conn.execute(
                "SELECT id, full_name, email FROM users WHERE LOWER(email) = ?",
                (normalized_email,),
            ).fetchone()
            if user_row is None:
                raise ValueError(
                    f"No registered user found with email '{normalized_email}'. Register the target account first."
                )

            target_user_id = int(user_row["id"])
            exp_cur = conn.execute(
                "UPDATE expenses SET user_id = ? WHERE user_id IS NULL",
                (target_user_id,),
            )
            bud_cur = conn.execute(
                "UPDATE monthly_budgets SET user_id = ? WHERE user_id IS NULL",
                (target_user_id,),
            )
            conn.commit()
        except Exception:
            conn.rollback()
            raise

    return {
        "target_user_id": target_user_id,
        "target_email": user_row["email"],
        "target_full_name": user_row["full_name"],
        "expenses_assigned": int(exp_cur.rowcount),
        "budgets_assigned": int(bud_cur.rowcount),
        "backup_path": backup_path,
    }


def init_db(db_target: Optional[str | os.PathLike[str]] = None) -> None:
    """Create tables and indexes safely without dropping data or creating placeholder users."""
    allowed_sql = ", ".join(f"'{cat}'" for cat in CATEGORIES)

    with get_connection(db_target) as conn:
        if conn.is_pg:
            conn.executescript(
                f"""
                CREATE TABLE IF NOT EXISTS users (
                    id SERIAL PRIMARY KEY,
                    full_name TEXT NOT NULL,
                    email TEXT NOT NULL UNIQUE,
                    password_hash TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS expenses (
                    id SERIAL PRIMARY KEY,
                    user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
                    title TEXT NOT NULL CHECK(length(trim(title)) > 0),
                    amount_paise BIGINT NOT NULL CHECK(amount_paise > 0),
                    category TEXT NOT NULL CHECK(category IN ({allowed_sql})),
                    expense_date TEXT NOT NULL CHECK(length(trim(expense_date)) = 10),
                    description TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS monthly_budgets (
                    id SERIAL PRIMARY KEY,
                    user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
                    month_year TEXT NOT NULL CHECK(length(trim(month_year)) = 7),
                    budget_paise BIGINT NOT NULL CHECK(budget_paise > 0),
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    UNIQUE(user_id, month_year)
                );
                """
            )
            exp_cols = _column_names(conn, "expenses")
            if "user_id" not in exp_cols:
                conn.execute("ALTER TABLE expenses ADD COLUMN user_id INTEGER REFERENCES users(id) ON DELETE CASCADE")

            bud_cols = _column_names(conn, "monthly_budgets")
            if "user_id" not in bud_cols:
                conn.execute("ALTER TABLE monthly_budgets ADD COLUMN user_id INTEGER REFERENCES users(id) ON DELETE CASCADE")
                conn.execute("ALTER TABLE monthly_budgets DROP CONSTRAINT IF EXISTS monthly_budgets_month_year_key")
                conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_budgets_user_month ON monthly_budgets(user_id, month_year)")

            conn.execute("CREATE INDEX IF NOT EXISTS idx_expenses_user_date ON expenses(user_id, expense_date DESC, id DESC)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_expenses_user_category ON expenses(user_id, category)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_budgets_user_month ON monthly_budgets(user_id, month_year)")
        else:
            conn.executescript(
                f"""
                CREATE TABLE IF NOT EXISTS users (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    full_name TEXT NOT NULL CHECK(length(trim(full_name)) > 0),
                    email TEXT NOT NULL UNIQUE CHECK(length(trim(email)) > 0),
                    password_hash TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS expenses (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
                    title TEXT NOT NULL CHECK(length(trim(title)) > 0),
                    amount_paise INTEGER NOT NULL CHECK(amount_paise > 0),
                    category TEXT NOT NULL CHECK(category IN ({allowed_sql})),
                    expense_date TEXT NOT NULL CHECK(length(trim(expense_date)) = 10),
                    description TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS monthly_budgets (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
                    month_year TEXT NOT NULL CHECK(length(trim(month_year)) = 7),
                    budget_paise INTEGER NOT NULL CHECK(budget_paise > 0),
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                """
            )
            exp_cols = _column_names(conn, "expenses")
            if "user_id" not in exp_cols:
                conn.execute("ALTER TABLE expenses ADD COLUMN user_id INTEGER REFERENCES users(id) ON DELETE CASCADE")

            bud_cols = _column_names(conn, "monthly_budgets")
            if "user_id" not in bud_cols:
                conn.execute("ALTER TABLE monthly_budgets ADD COLUMN user_id INTEGER REFERENCES users(id) ON DELETE CASCADE")

            # Migrate legacy single-column UNIQUE(month_year) table to per-user (user_id, month_year)
            idx_rows = conn.execute("PRAGMA index_list(monthly_budgets)").fetchall()
            has_old_month_unique = False
            for idx in idx_rows:
                if idx["unique"]:
                    cols = [c["name"] for c in conn.execute(f"PRAGMA index_info({idx['name']})").fetchall()]
                    if cols == ["month_year"]:
                        has_old_month_unique = True
                        break
            if has_old_month_unique:
                conn.executescript(
                    """
                    CREATE TABLE monthly_budgets_migrated (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
                        month_year TEXT NOT NULL CHECK(length(trim(month_year)) = 7),
                        budget_paise INTEGER NOT NULL CHECK(budget_paise > 0),
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    );
                    INSERT INTO monthly_budgets_migrated (id, user_id, month_year, budget_paise, created_at, updated_at)
                    SELECT id, user_id, month_year, budget_paise, created_at, updated_at FROM monthly_budgets;
                    DROP TABLE monthly_budgets;
                    ALTER TABLE monthly_budgets_migrated RENAME TO monthly_budgets;
                    """
                )

            conn.execute("CREATE INDEX IF NOT EXISTS idx_expenses_user_date ON expenses(user_id, expense_date DESC, id DESC)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_expenses_user_category ON expenses(user_id, category)")
            conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_budgets_user_month ON monthly_budgets(user_id, month_year)")

        conn.commit()


def _main_cli(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Database initialization and historical record migration CLI.")
    subparsers = parser.add_subparsers(dest="command", required=True)

    migrate_cmd = subparsers.add_parser("migrate", help="Assign unassigned historical expenses/budgets to an account.")
    migrate_cmd.add_argument("--to-email", required=True, help="Email address of the verified target user account.")
    migrate_cmd.add_argument("--db", default=None, help="Optional SQLite path or PostgreSQL DSN (defaults to env/app DB).")
    migrate_cmd.add_argument("--no-backup", action="store_true", help="Skip creating a SQLite backup before migrating.")

    args = parser.parse_args(argv)
    if args.command == "migrate":
        result = assign_unassigned_records_to_user(
            args.db,
            args.to_email,
            create_backup=not args.no_backup,
        )
        print(
            f"Migrated {result['expenses_assigned']} expenses and {result['budgets_assigned']} budgets "
            f"to {result['target_email']} (id={result['target_user_id']}). Backup: {result['backup_path'] or 'N/A'}"
        )
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(_main_cli())
