"""SQLite database connection, schema initialization, and monetary conversion helpers."""

from __future__ import annotations

import os
import sqlite3
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from typing import Any, Optional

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
    else:
        if dec_val <= Decimal("0"):
            raise ValueError("Amount must be greater than zero.")

    # Reject more than 2 decimal places when provided as text with fractional digits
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
        whole_str = f"{int(dec):,}"
        formatted_num = whole_str
    else:
        whole_part, frac_part = f"{dec:.2f}".split(".")
        formatted_num = f"{int(whole_part):,}.{frac_part}"

    if is_negative:
        return f"-₹{formatted_num}"
    if include_sign and int(paise) > 0:
        return f"+₹{formatted_num}"
    return f"₹{formatted_num}"


def resolve_db_path(db_path: Optional[str | os.PathLike[str]] = None) -> Path:
    """Resolve target SQLite file path and ensure parent directory exists."""
    target = Path(db_path) if db_path else DEFAULT_DB_PATH
    if str(target) != ":memory:":
        target.parent.mkdir(parents=True, exist_ok=True)
    return target


def get_connection(db_path: Optional[str | os.PathLike[str]] = None) -> sqlite3.Connection:
    """Open a SQLite connection with row factory and foreign keys enabled."""
    resolved = resolve_db_path(db_path)
    conn = sqlite3.connect(str(resolved), timeout=10.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def init_db(db_path: Optional[str | os.PathLike[str]] = None) -> None:
    """Create tables and indexes if they do not already exist."""
    allowed_sql = ", ".join(f"'{cat}'" for cat in CATEGORIES)
    schema_sql = f"""
    CREATE TABLE IF NOT EXISTS expenses (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        title TEXT NOT NULL CHECK(length(trim(title)) > 0),
        amount_paise INTEGER NOT NULL CHECK(amount_paise > 0),
        category TEXT NOT NULL CHECK(category IN ({allowed_sql})),
        expense_date TEXT NOT NULL CHECK(length(trim(expense_date)) = 10),
        description TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );

    CREATE INDEX IF NOT EXISTS idx_expenses_date ON expenses(expense_date DESC, id DESC);
    CREATE INDEX IF NOT EXISTS idx_expenses_category ON expenses(category);

    CREATE TABLE IF NOT EXISTS monthly_budgets (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        month_year TEXT NOT NULL UNIQUE CHECK(length(trim(month_year)) = 7),
        budget_paise INTEGER NOT NULL CHECK(budget_paise > 0),
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );
    """
    with get_connection(db_path) as conn:
        conn.executescript(schema_sql)
        conn.commit()
