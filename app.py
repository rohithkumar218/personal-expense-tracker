"""Multi-user authentication, validation, expense/budget isolation, and Flask routes."""

from __future__ import annotations

import csv
import hashlib
import hmac
import io
import os
import re
import secrets
import sqlite3
from datetime import datetime
from decimal import Decimal
from functools import wraps
from pathlib import Path
from typing import Any, Callable, Optional

from flask import (
    Flask,
    Response,
    g,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from werkzeug.security import check_password_hash, generate_password_hash

from database import (
    CATEGORIES,
    DEFAULT_DB_PATH,
    format_inr,
    get_connection,
    init_db,
    is_postgres_dsn,
    paise_to_number,
    parse_amount_to_paise,
    resolve_db_target,
    utc_now_iso,
)

DATE_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}$")
MONTH_PATTERN = re.compile(r"^\d{4}-\d{2}$")
EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]{2,}$")
DEV_FALLBACK_SECRET = "dev-local-session-secret-change-in-production"


def current_month_str() -> str:
    """Return current YYYY-MM string."""
    return datetime.now().strftime("%Y-%m")


def normalize_email(raw_email: Any) -> str:
    """Normalize email address to lowercase trimmed form."""
    if raw_email is None or not isinstance(raw_email, str):
        raise ValueError("Email address is required.")
    cleaned = raw_email.strip().lower()
    if not cleaned or len(cleaned) > 180 or not EMAIL_PATTERN.match(cleaned):
        raise ValueError("Please provide a valid email address.")
    return cleaned


def validate_full_name(raw_name: Any) -> str:
    """Validate user full name."""
    if raw_name is None or not isinstance(raw_name, str):
        raise ValueError("Full name is required.")
    cleaned = raw_name.strip()
    if len(cleaned) < 2:
        raise ValueError("Full name must be at least 2 characters long.")
    if len(cleaned) > 120:
        raise ValueError("Full name must be 120 characters or fewer.")
    return cleaned


def validate_password_strength(raw_password: Any) -> str:
    """Validate password strength (minimum 8 chars, letter and digit)."""
    if raw_password is None or not isinstance(raw_password, str):
        raise ValueError("Password is required.")
    pwd = raw_password
    if len(pwd) < 8:
        raise ValueError("Password must be at least 8 characters long.")
    if len(pwd) > 128:
        raise ValueError("Password must be 128 characters or fewer.")
    if not re.search(r"[A-Za-z]", pwd) or not re.search(r"\d", pwd):
        raise ValueError("Password must include both letters and numbers.")
    return pwd


def hash_password(password: str) -> str:
    """Hash password securely using Werkzeug PBKDF2-SHA256."""
    return generate_password_hash(password, method="pbkdf2:sha256", salt_length=16)


def verify_password(password_hash: str, password: str) -> bool:
    """Verify a plaintext password against a stored hash."""
    if not password_hash or not password:
        return False
    try:
        return check_password_hash(password_hash, password)
    except ValueError:
        return False


def validate_title(raw_title: Any) -> str:
    """Validate expense title is a non-empty string after stripping whitespace."""
    if raw_title is None or not isinstance(raw_title, str):
        raise ValueError("Expense title is required.")
    cleaned = raw_title.strip()
    if not cleaned:
        raise ValueError("Expense title cannot be empty or contain only spaces.")
    if len(cleaned) > 120:
        raise ValueError("Expense title must be 120 characters or fewer.")
    return cleaned


def validate_category(raw_category: Any) -> str:
    """Validate expense category against predefined categories."""
    if raw_category is None or not isinstance(raw_category, str):
        raise ValueError("Expense category is required.")
    cleaned = raw_category.strip()
    if cleaned not in CATEGORIES:
        raise ValueError(f"Invalid category '{cleaned}'. Must be one of: {', '.join(CATEGORIES)}.")
    return cleaned


FUTURE_DATE_ERROR_MESSAGE = "Future dates are not allowed. Please select today or a previous date."


def validate_date(raw_date: Any, field_name: str = "Expense date", *, allow_future: bool = True) -> str:
    """Validate strict YYYY-MM-DD calendar date and optionally reject future dates."""
    if raw_date is None or not isinstance(raw_date, str):
        raise ValueError(f"{field_name} is required.")
    cleaned = raw_date.strip()
    if not DATE_PATTERN.match(cleaned):
        raise ValueError(f"{field_name} must be in YYYY-MM-DD format.")
    try:
        parsed = datetime.strptime(cleaned, "%Y-%m-%d")
    except ValueError as exc:
        raise ValueError(f"{field_name} '{cleaned}' is not a valid calendar date.") from exc
    if parsed.year < 1900 or parsed.year > 2100:
        raise ValueError(f"{field_name} year must be between 1900 and 2100.")
    if not allow_future and parsed.date() > datetime.now().date():
        raise ValueError(FUTURE_DATE_ERROR_MESSAGE)
    return cleaned


def validate_month_year(raw_month: Any) -> str:
    """Validate YYYY-MM month string."""
    if raw_month is None or not isinstance(raw_month, str):
        raise ValueError("Month must be provided in YYYY-MM format.")
    cleaned = raw_month.strip()
    if not MONTH_PATTERN.match(cleaned):
        raise ValueError("Month must be in YYYY-MM format.")
    try:
        datetime.strptime(f"{cleaned}-01", "%Y-%m-%d")
    except ValueError as exc:
        raise ValueError(f"Month '{cleaned}' is not a valid calendar month.") from exc
    return cleaned


def validate_description(raw_description: Any) -> str:
    """Validate optional expense description."""
    if raw_description is None:
        return ""
    if not isinstance(raw_description, str):
        raise ValueError("Description must be text.")
    cleaned = raw_description.strip()
    if len(cleaned) > 400:
        raise ValueError("Description must be 400 characters or fewer.")
    return cleaned

def row_to_expense_dict(row: dict[str, Any]) -> dict[str, Any]:
    """Serialize an expenses database row into an API-friendly dictionary."""
    amount_paise = int(row["amount_paise"])
    return {
        "id": int(row["id"]),
        "user_id": int(row["user_id"]),
        "title": row["title"],
        "amount": paise_to_number(amount_paise),
        "amount_paise": amount_paise,
        "amount_formatted": format_inr(amount_paise),
        "category": row["category"],
        "expense_date": row["expense_date"],
        "description": row["description"] or "",
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def register_user(
    db_target: str | Path,
    payload: dict[str, Any],
) -> dict[str, Any]:
    """Validate and create a new user with a hashed password."""
    full_name = validate_full_name(payload.get("full_name"))
    email = normalize_email(payload.get("email"))
    password = validate_password_strength(payload.get("password"))
    confirm_password = payload.get("confirm_password")
    if confirm_password is not None and password != confirm_password:
        raise ValueError("Password and confirm password do not match.")

    now = utc_now_iso()
    pwd_hash = hash_password(password)

    with get_connection(db_target) as conn:
        existing = conn.execute("SELECT id FROM users WHERE email = ?", (email,)).fetchone()
        if existing is not None:
            raise ValueError("An account with this email address already exists.")
        try:
            cur = conn.execute(
                """
                INSERT INTO users (full_name, email, password_hash, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (full_name, email, pwd_hash, now),
            )
            conn.commit()
        except sqlite3.IntegrityError as exc:
            raise ValueError("An account with this email address already exists.") from exc
        except Exception as exc:
            if "unique" in str(exc).lower() or "duplicate" in str(exc).lower():
                raise ValueError("An account with this email address already exists.") from exc
            raise

        user_id = int(cur.lastrowid)
        row = conn.execute(
            "SELECT id, full_name, email, created_at FROM users WHERE id = ?",
            (user_id,),
        ).fetchone()
    return dict(row)


def authenticate_user(
    db_target: str | Path,
    raw_email: Any,
    raw_password: Any,
) -> Optional[dict[str, Any]]:
    """Verify user credentials and return safe user dict without password hash."""
    if not isinstance(raw_email, str) or not isinstance(raw_password, str):
        return None
    cleaned_email = raw_email.strip().lower()
    if not cleaned_email or not raw_password:
        return None

    with get_connection(db_target) as conn:
        row = conn.execute(
            "SELECT id, full_name, email, password_hash, created_at FROM users WHERE email = ?",
            (cleaned_email,),
        ).fetchone()

    if row is None or not verify_password(row["password_hash"], raw_password):
        return None

    return {
        "id": int(row["id"]),
        "full_name": row["full_name"],
        "email": row["email"],
        "created_at": row["created_at"],
    }


def get_user_by_id(db_target: str | Path, user_id: int) -> Optional[dict[str, Any]]:
    """Fetch user profile metadata without password hash."""
    with get_connection(db_target) as conn:
        row = conn.execute(
            "SELECT id, full_name, email, created_at FROM users WHERE id = ?",
            (int(user_id),),
        ).fetchone()
    if row is None:
        return None
    return {
        "id": int(row["id"]),
        "full_name": row["full_name"],
        "email": row["email"],
        "created_at": row["created_at"],
    }


def create_expense(
    db_target: str | Path,
    user_id: int,
    payload: dict[str, Any],
) -> dict[str, Any]:
    """Validate and insert a new expense scoped strictly to user_id."""
    owner_id = int(user_id)
    title = validate_title(payload.get("title"))
    amount_paise = parse_amount_to_paise(payload.get("amount"), allow_zero=False)
    category = validate_category(payload.get("category"))
    expense_date = validate_date(payload.get("expense_date"), "Expense date", allow_future=False)
    description = validate_description(payload.get("description"))
    now = utc_now_iso()

    with get_connection(db_target) as conn:
        cur = conn.execute(
            """
            INSERT INTO expenses (
                user_id, title, amount_paise, category, expense_date, description, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (owner_id, title, amount_paise, category, expense_date, description, now, now),
        )
        expense_id = cur.lastrowid
        conn.commit()
        row = conn.execute(
            "SELECT * FROM expenses WHERE id = ? AND user_id = ?",
            (expense_id, owner_id),
        ).fetchone()
    return row_to_expense_dict(row)


def update_expense(
    db_target: str | Path,
    user_id: int,
    expense_id: int,
    payload: dict[str, Any],
) -> Optional[dict[str, Any]]:
    """Update an expense in place only when owned by user_id; returns None if not found/owned."""
    owner_id = int(user_id)
    with get_connection(db_target) as conn:
        existing = conn.execute(
            "SELECT * FROM expenses WHERE id = ? AND user_id = ?",
            (int(expense_id), owner_id),
        ).fetchone()
        if existing is None:
            return None

        title = (
            validate_title(payload["title"])
            if "title" in payload
            else validate_title(existing["title"])
        )
        amount_paise = (
            parse_amount_to_paise(payload["amount"], allow_zero=False)
            if "amount" in payload
            else int(existing["amount_paise"])
        )
        category = (
            validate_category(payload["category"])
            if "category" in payload
            else validate_category(existing["category"])
        )
        expense_date = (
            validate_date(payload["expense_date"], "Expense date", allow_future=False)
            if "expense_date" in payload
            else validate_date(existing["expense_date"], "Expense date", allow_future=False)
        )
        description = (
            validate_description(payload["description"])
            if "description" in payload
            else (existing["description"] or "")
        )
        now = utc_now_iso()

        conn.execute(
            """
            UPDATE expenses
            SET title = ?,
                amount_paise = ?,
                category = ?,
                expense_date = ?,
                description = ?,
                updated_at = ?
            WHERE id = ? AND user_id = ?
            """,
            (title, amount_paise, category, expense_date, description, now, int(expense_id), owner_id),
        )
        conn.commit()
        updated = conn.execute(
            "SELECT * FROM expenses WHERE id = ? AND user_id = ?",
            (int(expense_id), owner_id),
        ).fetchone()
    return row_to_expense_dict(updated) if updated else None


def delete_expense(db_target: str | Path, user_id: int, expense_id: int) -> bool:
    """Delete an expense only if owned by user_id; returns True if removed."""
    with get_connection(db_target) as conn:
        cur = conn.execute(
            "DELETE FROM expenses WHERE id = ? AND user_id = ?",
            (int(expense_id), int(user_id)),
        )
        conn.commit()
        return cur.rowcount > 0


def query_expenses(
    db_target: str | Path,
    user_id: int,
    *,
    category: Optional[str] = None,
    search: Optional[str] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    month: Optional[str] = None,
    sort_by: str = "date",
    sort_order: str = "desc",
) -> list[dict[str, Any]]:
    """Query expenses strictly scoped to user_id with combined filters."""
    clauses: list[str] = ["user_id = ?"]
    params: list[Any] = [int(user_id)]

    if category and category.strip() and category.strip().lower() != "all":
        valid_cat = validate_category(category)
        clauses.append("category = ?")
        params.append(valid_cat)

    if search and search.strip():
        clauses.append("LOWER(title) LIKE ?")
        params.append(f"%{search.strip().lower()}%")

    if start_date and start_date.strip():
        valid_start = validate_date(start_date, "Start date")
        clauses.append("expense_date >= ?")
        params.append(valid_start)

    if end_date and end_date.strip():
        valid_end = validate_date(end_date, "End date")
        clauses.append("expense_date <= ?")
        params.append(valid_end)

    if start_date and end_date and validate_date(start_date) > validate_date(end_date):
        raise ValueError("Start date cannot be after end date.")

    if month and month.strip() and month.strip().lower() != "all":
        valid_month = validate_month_year(month)
        clauses.append("substr(expense_date, 1, 7) = ?")
        params.append(valid_month)

    order_col = "amount_paise" if sort_by == "amount" else "expense_date"
    direction = "ASC" if str(sort_order).lower() == "asc" else "DESC"
    order_sql = (
        f"ORDER BY {order_col} {direction}, id DESC"
        if order_col == "amount_paise"
        else f"ORDER BY expense_date {direction}, id {direction}"
    )

    sql = f"SELECT * FROM expenses WHERE {' AND '.join(clauses)} {order_sql}"
    with get_connection(db_target) as conn:
        rows = conn.execute(sql, params).fetchall()
    return [row_to_expense_dict(r) for r in rows]

def get_budget_for_month(db_target: str | Path, user_id: int, month_year: str) -> dict[str, Any]:
    """Retrieve budget record for a given YYYY-MM month scoped to user_id."""
    valid_month = validate_month_year(month_year)
    with get_connection(db_target) as conn:
        row = conn.execute(
            "SELECT * FROM monthly_budgets WHERE user_id = ? AND month_year = ?",
            (int(user_id), valid_month),
        ).fetchone()

    if row is None:
        return {
            "month_year": valid_month,
            "has_budget": False,
            "budget": 0.0,
            "budget_paise": 0,
            "budget_formatted": "₹0",
            "updated_at": None,
        }

    budget_paise = int(row["budget_paise"])
    return {
        "month_year": row["month_year"],
        "has_budget": True,
        "budget": paise_to_number(budget_paise),
        "budget_paise": budget_paise,
        "budget_formatted": format_inr(budget_paise),
        "updated_at": row["updated_at"],
    }


def set_budget_for_month(
    db_target: str | Path,
    user_id: int,
    month_year: str,
    raw_budget: Any,
) -> dict[str, Any]:
    """Insert or update monthly budget in integer paise for a single user."""
    owner_id = int(user_id)
    valid_month = validate_month_year(month_year)
    budget_paise = parse_amount_to_paise(raw_budget, allow_zero=False)
    now = utc_now_iso()

    with get_connection(db_target) as conn:
        existing = conn.execute(
            "SELECT id FROM monthly_budgets WHERE user_id = ? AND month_year = ?",
            (owner_id, valid_month),
        ).fetchone()
        if existing is not None:
            conn.execute(
                """
                UPDATE monthly_budgets
                SET budget_paise = ?, updated_at = ?
                WHERE id = ? AND user_id = ?
                """,
                (budget_paise, now, int(existing["id"]), owner_id),
            )
        else:
            conn.execute(
                """
                INSERT INTO monthly_budgets (user_id, month_year, budget_paise, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (owner_id, valid_month, budget_paise, now, now),
            )
        conn.commit()
    return get_budget_for_month(db_target, owner_id, valid_month)


def compute_summary(
    db_target: str | Path,
    user_id: int,
    *,
    month_year: Optional[str] = None,
) -> dict[str, Any]:
    """Compute spending totals, category totals, highest category, and budget status for user_id."""
    owner_id = int(user_id)
    selected_month = validate_month_year(month_year) if month_year else None
    budget_info = get_budget_for_month(db_target, owner_id, selected_month or current_month_str())

    cat_totals_paise: dict[str, int] = {cat: 0 for cat in CATEGORIES}
    total_paise = 0
    total_count = 0

    with get_connection(db_target) as conn:
        if selected_month:
            rows = conn.execute(
                """
                SELECT category, COUNT(*) AS cnt, COALESCE(SUM(amount_paise), 0) AS sum_paise
                FROM expenses
                WHERE user_id = ? AND substr(expense_date, 1, 7) = ?
                GROUP BY category
                """,
                (owner_id, selected_month),
            ).fetchall()
            recent_rows = conn.execute(
                """
                SELECT * FROM expenses
                WHERE user_id = ? AND substr(expense_date, 1, 7) = ?
                ORDER BY expense_date DESC, id DESC
                LIMIT 6
                """,
                (owner_id, selected_month),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT category, COUNT(*) AS cnt, COALESCE(SUM(amount_paise), 0) AS sum_paise
                FROM expenses
                WHERE user_id = ?
                GROUP BY category
                """,
                (owner_id,),
            ).fetchall()
            recent_rows = conn.execute(
                """
                SELECT * FROM expenses
                WHERE user_id = ?
                ORDER BY expense_date DESC, id DESC
                LIMIT 6
                """,
                (owner_id,),
            ).fetchall()

    for r in rows:
        cat_name = r["category"]
        cat_sum = int(r["sum_paise"])
        cat_cnt = int(r["cnt"])
        if cat_name in cat_totals_paise:
            cat_totals_paise[cat_name] = cat_sum
        total_paise += cat_sum
        total_count += cat_cnt

    highest_category: Optional[str] = None
    highest_paise = 0
    for cat in CATEGORIES:
        if cat_totals_paise[cat] > highest_paise:
            highest_paise = cat_totals_paise[cat]
            highest_category = cat

    budget_paise = int(budget_info["budget_paise"]) if budget_info["has_budget"] else 0
    remaining_paise = budget_paise - total_paise
    budget_exceeded = bool(budget_info["has_budget"] and total_paise > budget_paise)
    utilization_pct = (
        round(float((Decimal(total_paise) / Decimal(budget_paise)) * Decimal("100")), 1)
        if budget_info["has_budget"] and budget_paise > 0
        else 0.0
    )

    category_breakdown = [
        {
            "category": cat,
            "amount_paise": cat_totals_paise[cat],
            "amount": paise_to_number(cat_totals_paise[cat]),
            "amount_formatted": format_inr(cat_totals_paise[cat]),
        }
        for cat in CATEGORIES
    ]

    return {
        "month_year": selected_month or "all",
        "budget_month": budget_info["month_year"],
        "has_budget": budget_info["has_budget"],
        "total_spent": paise_to_number(total_paise),
        "total_spent_paise": total_paise,
        "total_spent_formatted": format_inr(total_paise),
        "total_expenses": total_count,
        "category_totals": {cat: paise_to_number(cat_totals_paise[cat]) for cat in CATEGORIES},
        "category_totals_paise": cat_totals_paise,
        "category_totals_formatted": {
            cat: format_inr(cat_totals_paise[cat]) for cat in CATEGORIES
        },
        "category_breakdown": category_breakdown,
        "highest_category": highest_category,
        "highest_category_amount": paise_to_number(highest_paise) if highest_category else 0.0,
        "highest_category_formatted": format_inr(highest_paise) if highest_category else "₹0",
        "monthly_budget": paise_to_number(budget_paise),
        "monthly_budget_paise": budget_paise,
        "monthly_budget_formatted": format_inr(budget_paise),
        "remaining_budget": paise_to_number(remaining_paise),
        "remaining_budget_paise": remaining_paise,
        "remaining_budget_formatted": format_inr(remaining_paise),
        "budget_exceeded": budget_exceeded,
        "utilization_pct": utilization_pct,
        "recent_expenses": [row_to_expense_dict(r) for r in recent_rows],
    }


def get_analytics(
    db_target: str | Path,
    user_id: int,
    *,
    month_year: Optional[str] = None,
) -> dict[str, Any]:
    """Return category breakdown and monthly spending series scoped to user_id."""
    owner_id = int(user_id)
    summary = compute_summary(db_target, owner_id, month_year=month_year)

    with get_connection(db_target) as conn:
        monthly_rows = conn.execute(
            """
            SELECT substr(expense_date, 1, 7) AS ym, COALESCE(SUM(amount_paise), 0) AS sum_paise
            FROM expenses
            WHERE user_id = ?
            GROUP BY ym
            ORDER BY ym ASC
            """,
            (owner_id,),
        ).fetchall()

    monthly_series = [
        {
            "month": r["ym"],
            "amount_paise": int(r["sum_paise"]),
            "amount": paise_to_number(int(r["sum_paise"])),
            "amount_formatted": format_inr(int(r["sum_paise"])),
        }
        for r in monthly_rows
    ]

    return {
        "month_year": summary["month_year"],
        "categories": list(CATEGORIES),
        "category_amounts": [summary["category_totals"][cat] for cat in CATEGORIES],
        "category_amounts_paise": [summary["category_totals_paise"][cat] for cat in CATEGORIES],
        "category_breakdown": summary["category_breakdown"],
        "monthly_labels": [item["month"] for item in monthly_series],
        "monthly_amounts": [item["amount"] for item in monthly_series],
        "monthly_amounts_paise": [item["amount_paise"] for item in monthly_series],
        "monthly_series": monthly_series,
        "total_spent": summary["total_spent"],
        "total_expenses": summary["total_expenses"],
        "highest_category": summary["highest_category"],
    }

def _ensure_csrf_token() -> str:
    token = session.get("_csrf_token")
    if not token or not isinstance(token, str):
        token = secrets.token_urlsafe(32)
        session["_csrf_token"] = token
    return token


def _verify_csrf_token() -> bool:
    expected = session.get("_csrf_token")
    if not expected or not isinstance(expected, str):
        return False
    supplied = request.headers.get("X-CSRF-Token")
    if not supplied and request.is_json:
        body = request.get_json(silent=True)
        if isinstance(body, dict):
            supplied = body.get("csrf_token")
    if not supplied:
        supplied = request.form.get("csrf_token")
    if not supplied or not isinstance(supplied, str):
        return False
    return hmac.compare_digest(expected.encode("utf-8"), supplied.encode("utf-8"))


def create_app(db_path: Optional[str | Path] = None) -> Flask:
    """Application factory creating and configuring the multi-user Flask app."""
    app = Flask(
        __name__,
        template_folder="templates",
        static_folder="static",
    )
    app.config["JSON_SORT_KEYS"] = False

    env_secret = os.environ.get("SECRET_KEY", "").strip()
    if env_secret:
        app.config["SECRET_KEY"] = env_secret
    else:
        # Derive a deterministic per-process/per-db secret for local dev/tests when SECRET_KEY is unset
        target_seed = str(db_path or os.environ.get("EXPENSE_TRACKER_DB") or os.environ.get("DATABASE_URL") or DEFAULT_DB_PATH)
        app.config["SECRET_KEY"] = hashlib.sha256(f"{DEV_FALLBACK_SECRET}:{target_seed}".encode("utf-8")).hexdigest()

    is_production = (
        os.environ.get("FLASK_ENV", "").lower() == "production"
        or os.environ.get("RENDER", "").lower() == "true"
        or bool(os.environ.get("DATABASE_URL", "").strip())
    )
    app.config["SESSION_COOKIE_HTTPONLY"] = True
    app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
    app.config["SESSION_COOKIE_SECURE"] = bool(os.environ.get("SESSION_COOKIE_SECURE", "true" if is_production else "false").lower() in ("1", "true", "yes"))
    app.config["PERMANENT_SESSION_LIFETIME"] = 60 * 60 * 24 * 7

    resolved_target = resolve_db_target(db_path)
    app.config["DB_TARGET"] = resolved_target
    app.config["DB_PATH"] = resolved_target
    app.config["IS_POSTGRES"] = is_postgres_dsn(resolved_target)

    init_db(app.config["DB_TARGET"])

    def active_db() -> str:
        return str(app.config["DB_TARGET"])

    @app.before_request
    def load_current_user_and_csrf():
        g.current_user = None
        user_id = session.get("user_id")
        if user_id is not None:
            try:
                user = get_user_by_id(active_db(), int(user_id))
            except (ValueError, TypeError):
                user = None
            if user is not None:
                g.current_user = user
            else:
                session.pop("user_id", None)

        csrf = _ensure_csrf_token()
        g.csrf_token = csrf

        if request.method in ("POST", "PUT", "PATCH", "DELETE"):
            # Allow JSON API calls or form calls with valid CSRF token
            if request.endpoint not in ("api_login", "api_register", "login_page", "register_page"):
                if not _verify_csrf_token():
                    if request.path.startswith("/api/"):
                        return jsonify({"error": "Invalid or missing CSRF token."}), 403
                    return redirect(url_for("login_page"))

    @app.after_request
    def apply_security_headers(response: Response) -> Response:
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        if g.get("current_user") is None and request.endpoint in ("index_page", "transactions_page", "budget_page"):
            response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, private"
        return response

    def login_required_page(view_func: Callable[..., Any]) -> Callable[..., Any]:
        @wraps(view_func)
        def wrapped(*args: Any, **kwargs: Any):
            if g.get("current_user") is None:
                return redirect(url_for("login_page", next=request.path))
            return view_func(*args, **kwargs)
        return wrapped

    def login_required_api(view_func: Callable[..., Any]) -> Callable[..., Any]:
        @wraps(view_func)
        def wrapped(*args: Any, **kwargs: Any):
            if g.get("current_user") is None:
                return jsonify({"error": "Authentication required."}), 401
            return view_func(*args, **kwargs)
        return wrapped

    def current_user_id() -> int:
        return int(g.current_user["id"])

    def _safe_next_url(raw_next: Optional[str]) -> str:
        if not raw_next or not isinstance(raw_next, str):
            return url_for("index_page")
        cleaned = raw_next.strip()
        if cleaned.startswith("/") and not cleaned.startswith("//"):
            return cleaned
        return url_for("index_page")

    def _render_auth_form(template_name: str, *, error: str = "", success: str = "", form_values: Optional[dict[str, str]] = None, status_code: int = 200):
        resp = Response(
            render_template(
                template_name,
                error=error,
                success=success,
                form_values=form_values or {},
                csrf_token=g.csrf_token,
            ),
            status=status_code,
        )
        return resp

    @app.route("/register", methods=["GET", "POST"])
    def register_page():
        if g.get("current_user") is not None:
            return redirect(url_for("index_page"))
        if request.method == "POST":
            form_data = {
                "full_name": request.form.get("full_name", ""),
                "email": request.form.get("email", ""),
            }
            payload = {
                "full_name": request.form.get("full_name", ""),
                "email": request.form.get("email", ""),
                "password": request.form.get("password", ""),
                "confirm_password": request.form.get("confirm_password", ""),
            }
            try:
                user = register_user(active_db(), payload)
                session.clear()
                session["user_id"] = int(user["id"])
                session.permanent = True
                _ensure_csrf_token()
                return redirect(url_for("index_page"))
            except ValueError as exc:
                return _render_auth_form("register.html", error=str(exc), form_values=form_data, status_code=400)
        return _render_auth_form("register.html")

    @app.route("/login", methods=["GET", "POST"])
    def login_page():
        next_url = _safe_next_url(request.args.get("next") or request.form.get("next"))
        if g.get("current_user") is not None:
            return redirect(next_url)
        if request.method == "POST":
            email_val = request.form.get("email", "")
            pwd_val = request.form.get("password", "")
            user = authenticate_user(active_db(), email_val, pwd_val)
            if user is None:
                return _render_auth_form(
                    "login.html",
                    error="Invalid email address or password.",
                    form_values={"email": str(email_val).strip()},
                    status_code=401,
                )
            session.clear()
            session["user_id"] = int(user["id"])
            session.permanent = True
            _ensure_csrf_token()
            return redirect(next_url)
        return _render_auth_form("login.html")

    @app.route("/logout", methods=["GET", "POST"])
    def logout_page():
        if request.method == "POST" and not _verify_csrf_token():
            return redirect(url_for("login_page"))
        session.clear()
        resp = redirect(url_for("login_page"))
        resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, private"
        return resp

    @app.post("/api/auth/register")
    def api_register():
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            return jsonify({"error": "Request body must be valid JSON."}), 400
        try:
            user = register_user(active_db(), payload)
            session.clear()
            session["user_id"] = int(user["id"])
            session.permanent = True
            csrf = _ensure_csrf_token()
            return jsonify({"user": user, "csrf_token": csrf, "message": "Account created successfully."}), 201
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400

    @app.post("/api/auth/login")
    def api_login():
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            return jsonify({"error": "Request body must be valid JSON."}), 400
        user = authenticate_user(active_db(), payload.get("email"), payload.get("password"))
        if user is None:
            return jsonify({"error": "Invalid email address or password."}), 401
        session.clear()
        session["user_id"] = int(user["id"])
        session.permanent = True
        csrf = _ensure_csrf_token()
        return jsonify({"user": user, "csrf_token": csrf, "message": "Logged in successfully."}), 200

    @app.post("/api/auth/logout")
    def api_logout():
        session.clear()
        return jsonify({"logged_out": True, "message": "Logged out successfully."}), 200

    @app.get("/api/auth/me")
    @login_required_api
    def api_auth_me():
        return jsonify({"user": g.current_user, "csrf_token": g.csrf_token}), 200

    @app.route("/")
    @login_required_page
    def index_page() -> str:
        return render_template(
            "dashboard.html",
            active_page="dashboard",
            categories=CATEGORIES,
            current_user=g.current_user,
            csrf_token=g.csrf_token,
        )

    @app.route("/transactions")
    @login_required_page
    def transactions_page() -> str:
        return render_template(
            "transactions.html",
            active_page="transactions",
            categories=CATEGORIES,
            current_user=g.current_user,
            csrf_token=g.csrf_token,
        )

    @app.route("/budget")
    @login_required_page
    def budget_page() -> str:
        return render_template(
            "budget.html",
            active_page="budget",
            categories=CATEGORIES,
            current_user=g.current_user,
            csrf_token=g.csrf_token,
        )

    @app.get("/api/health")
    def api_health():
        return jsonify({"status": "ok", "backend": "postgres" if app.config["IS_POSTGRES"] else "sqlite"}), 200

    @app.get("/api/expenses")
    @login_required_api
    def api_list_expenses():
        try:
            items = query_expenses(
                active_db(),
                current_user_id(),
                category=request.args.get("category"),
                search=request.args.get("search"),
                start_date=request.args.get("start_date"),
                end_date=request.args.get("end_date"),
                month=request.args.get("month"),
                sort_by=request.args.get("sort_by", "date"),
                sort_order=request.args.get("sort_order", "desc"),
            )
            return jsonify({"expenses": items, "count": len(items)}), 200
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400

    @app.post("/api/expenses")
    @login_required_api
    def api_create_expense():
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            return jsonify({"error": "Request body must be valid JSON."}), 400
        try:
            created = create_expense(active_db(), current_user_id(), payload)
            return jsonify({"expense": created, "message": "Expense added successfully."}), 201
        except (ValueError, sqlite3.IntegrityError) as exc:
            return jsonify({"error": str(exc)}), 400

    @app.get("/api/expenses/<int:expense_id>")
    @login_required_api
    def api_get_expense(expense_id: int):
        with get_connection(active_db()) as conn:
            row = conn.execute(
                "SELECT * FROM expenses WHERE id = ? AND user_id = ?",
                (int(expense_id), current_user_id()),
            ).fetchone()
        if row is None:
            return jsonify({"error": "Expense not found."}), 404
        return jsonify({"expense": row_to_expense_dict(row)}), 200

    @app.route("/api/expenses/<int:expense_id>", methods=["PUT", "PATCH"])
    @login_required_api
    def api_update_expense(expense_id: int):
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            return jsonify({"error": "Request body must be valid JSON."}), 400
        try:
            updated = update_expense(active_db(), current_user_id(), int(expense_id), payload)
            if updated is None:
                return jsonify({"error": "Expense not found."}), 404
            return jsonify({"expense": updated, "message": "Expense updated successfully."}), 200
        except (ValueError, sqlite3.IntegrityError) as exc:
            return jsonify({"error": str(exc)}), 400

    @app.delete("/api/expenses/<int:expense_id>")
    @login_required_api
    def api_delete_expense(expense_id: int):
        deleted = delete_expense(active_db(), current_user_id(), int(expense_id))
        if not deleted:
            return jsonify({"error": "Expense not found."}), 404
        return jsonify({"deleted": True, "id": int(expense_id), "message": "Expense deleted."}), 200

    @app.get("/api/expenses/export")
    @login_required_api
    def api_export_expenses_csv():
        try:
            items = query_expenses(
                active_db(),
                current_user_id(),
                category=request.args.get("category"),
                search=request.args.get("search"),
                start_date=request.args.get("start_date"),
                end_date=request.args.get("end_date"),
                month=request.args.get("month"),
            )
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400

        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(["ID", "Title", "Amount (INR)", "Category", "Date", "Description"])
        for item in items:
            writer.writerow(
                [
                    item["id"],
                    item["title"],
                    f"{item['amount']:.2f}",
                    item["category"],
                    item["expense_date"],
                    item["description"],
                ]
            )
        return Response(
            output.getvalue(),
            mimetype="text/csv",
            headers={"Content-Disposition": "attachment; filename=expenses.csv"},
        )

    @app.get("/api/budget")
    @login_required_api
    def api_get_budget():
        raw_month = request.args.get("month") or current_month_str()
        try:
            budget = get_budget_for_month(active_db(), current_user_id(), raw_month)
            return jsonify({"budget": budget}), 200
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400

    @app.post("/api/budget")
    @login_required_api
    def api_set_budget():
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            return jsonify({"error": "Request body must be valid JSON."}), 400
        raw_month = payload.get("month_year") or payload.get("month") or current_month_str()
        raw_amount = payload.get("budget") if "budget" in payload else payload.get("amount")
        try:
            budget = set_budget_for_month(active_db(), current_user_id(), raw_month, raw_amount)
            return jsonify({"budget": budget, "message": "Monthly budget saved."}), 200
        except (ValueError, sqlite3.IntegrityError) as exc:
            return jsonify({"error": str(exc)}), 400

    @app.get("/api/summary")
    @login_required_api
    def api_summary():
        raw_month = request.args.get("month")
        try:
            month_param = None if (not raw_month or raw_month == "all") else raw_month
            summary = compute_summary(active_db(), current_user_id(), month_year=month_param)
            return jsonify({"summary": summary}), 200
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400

    @app.get("/api/analytics")
    @login_required_api
    def api_analytics():
        raw_month = request.args.get("month")
        try:
            month_param = None if (not raw_month or raw_month == "all") else raw_month
            analytics = get_analytics(active_db(), current_user_id(), month_year=month_param)
            return jsonify({"analytics": analytics}), 200
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400

    return app


if __name__ == "__main__":
    flask_app = create_app()
    port = int(os.environ.get("PORT", "5000"))
    flask_app.run(host="127.0.0.1", port=port, debug=False)
