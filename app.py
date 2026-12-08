"""Flask backend application and business logic for Personal Expense Tracker."""

from __future__ import annotations

import csv
import io
import os
import re
import sqlite3
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Optional

from flask import Flask, Response, jsonify, render_template, request

from database import (
    CATEGORIES,
    DEFAULT_DB_PATH,
    format_inr,
    get_connection,
    init_db,
    paise_to_number,
    parse_amount_to_paise,
    utc_now_iso,
)

DATE_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}$")
MONTH_PATTERN = re.compile(r"^\d{4}-\d{2}$")


def current_month_str() -> str:
    """Return current local/UTC YYYY-MM string."""
    return datetime.now().strftime("%Y-%m")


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
        raise ValueError(
            f"Invalid category '{cleaned}'. Must be one of: {', '.join(CATEGORIES)}."
        )
    return cleaned


def validate_date(raw_date: Any, field_name: str = "Expense date") -> str:
    """Validate strict YYYY-MM-DD calendar date."""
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


def row_to_expense_dict(row: sqlite3.Row) -> dict[str, Any]:
    """Serialize an expenses database row into an API-friendly dictionary."""
    amount_paise = int(row["amount_paise"])
    return {
        "id": int(row["id"]),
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


def create_expense(
    db_path: str | Path,
    payload: dict[str, Any],
) -> dict[str, Any]:
    """Validate and insert a new expense into SQLite."""
    title = validate_title(payload.get("title"))
    amount_paise = parse_amount_to_paise(payload.get("amount"), allow_zero=False)
    category = validate_category(payload.get("category"))
    expense_date = validate_date(payload.get("expense_date"), "Expense date")
    description = validate_description(payload.get("description"))
    now = utc_now_iso()

    with get_connection(db_path) as conn:
        cursor = conn.execute(
            """
            INSERT INTO expenses (
                title, amount_paise, category, expense_date, description, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (title, amount_paise, category, expense_date, description, now, now),
        )
        expense_id = cursor.lastrowid
        conn.commit()
        row = conn.execute("SELECT * FROM expenses WHERE id = ?", (expense_id,)).fetchone()
    return row_to_expense_dict(row)


def update_expense(
    db_path: str | Path,
    expense_id: int,
    payload: dict[str, Any],
) -> Optional[dict[str, Any]]:
    """Validate and update an existing expense in place without duplicating records."""
    with get_connection(db_path) as conn:
        existing = conn.execute("SELECT * FROM expenses WHERE id = ?", (expense_id,)).fetchone()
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
            validate_date(payload["expense_date"], "Expense date")
            if "expense_date" in payload
            else validate_date(existing["expense_date"], "Expense date")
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
            WHERE id = ?
            """,
            (title, amount_paise, category, expense_date, description, now, expense_id),
        )
        conn.commit()
        updated = conn.execute("SELECT * FROM expenses WHERE id = ?", (expense_id,)).fetchone()
    return row_to_expense_dict(updated)


def delete_expense(db_path: str | Path, expense_id: int) -> bool:
    """Delete an expense by ID; returns True if a record was removed."""
    with get_connection(db_path) as conn:
        cursor = conn.execute("DELETE FROM expenses WHERE id = ?", (expense_id,))
        conn.commit()
        return cursor.rowcount > 0


def query_expenses(
    db_path: str | Path,
    *,
    category: Optional[str] = None,
    search: Optional[str] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    month: Optional[str] = None,
    sort_by: str = "date",
    sort_order: str = "desc",
) -> list[dict[str, Any]]:
    """Query expenses with combined search and filter criteria."""
    clauses: list[str] = []
    params: list[Any] = []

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

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    sql = f"SELECT * FROM expenses {where_sql} {order_sql}"

    with get_connection(db_path) as conn:
        rows = conn.execute(sql, params).fetchall()
    return [row_to_expense_dict(r) for r in rows]


def get_budget_for_month(db_path: str | Path, month_year: str) -> dict[str, Any]:
    """Retrieve budget record for a given YYYY-MM month."""
    valid_month = validate_month_year(month_year)
    with get_connection(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM monthly_budgets WHERE month_year = ?",
            (valid_month,),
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
    db_path: str | Path,
    month_year: str,
    raw_budget: Any,
) -> dict[str, Any]:
    """Insert or update monthly budget in integer paise."""
    valid_month = validate_month_year(month_year)
    budget_paise = parse_amount_to_paise(raw_budget, allow_zero=False)
    now = utc_now_iso()

    with get_connection(db_path) as conn:
        conn.execute(
            """
            INSERT INTO monthly_budgets (month_year, budget_paise, created_at, updated_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(month_year) DO UPDATE SET
                budget_paise = excluded.budget_paise,
                updated_at = excluded.updated_at
            """,
            (valid_month, budget_paise, now, now),
        )
        conn.commit()
    return get_budget_for_month(db_path, valid_month)


def compute_summary(
    db_path: str | Path,
    *,
    month_year: Optional[str] = None,
) -> dict[str, Any]:
    """Compute spending totals, category totals, highest category, and budget status."""
    selected_month = validate_month_year(month_year) if month_year else None
    budget_info = get_budget_for_month(db_path, selected_month or current_month_str())

    cat_totals_paise: dict[str, int] = {cat: 0 for cat in CATEGORIES}
    total_paise = 0
    total_count = 0

    with get_connection(db_path) as conn:
        if selected_month:
            rows = conn.execute(
                """
                SELECT category, COUNT(*) AS cnt, COALESCE(SUM(amount_paise), 0) AS sum_paise
                FROM expenses
                WHERE substr(expense_date, 1, 7) = ?
                GROUP BY category
                """,
                (selected_month,),
            ).fetchall()
            recent_rows = conn.execute(
                """
                SELECT * FROM expenses
                WHERE substr(expense_date, 1, 7) = ?
                ORDER BY expense_date DESC, id DESC
                LIMIT 6
                """,
                (selected_month,),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT category, COUNT(*) AS cnt, COALESCE(SUM(amount_paise), 0) AS sum_paise
                FROM expenses
                GROUP BY category
                """
            ).fetchall()
            recent_rows = conn.execute(
                """
                SELECT * FROM expenses
                ORDER BY expense_date DESC, id DESC
                LIMIT 6
                """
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
    db_path: str | Path,
    *,
    month_year: Optional[str] = None,
) -> dict[str, Any]:
    """Return category breakdown and monthly spending series for Chart.js."""
    summary = compute_summary(db_path, month_year=month_year)

    with get_connection(db_path) as conn:
        monthly_rows = conn.execute(
            """
            SELECT substr(expense_date, 1, 7) AS ym, COALESCE(SUM(amount_paise), 0) AS sum_paise
            FROM expenses
            GROUP BY ym
            ORDER BY ym ASC
            """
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


def create_app(db_path: Optional[str | Path] = None) -> Flask:
    """Application factory creating and configuring the Flask app."""
    app = Flask(
        __name__,
        template_folder="templates",
        static_folder="static",
    )
    app.config["JSON_SORT_KEYS"] = False
    app.config["DB_PATH"] = str(db_path or os.environ.get("EXPENSE_TRACKER_DB") or DEFAULT_DB_PATH)

    init_db(app.config["DB_PATH"])

    def active_db() -> str:
        return str(app.config["DB_PATH"])

    @app.route("/")
    def index_page() -> str:
        return render_template("dashboard.html", active_page="dashboard", categories=CATEGORIES)

    @app.route("/transactions")
    def transactions_page() -> str:
        return render_template(
            "transactions.html", active_page="transactions", categories=CATEGORIES
        )

    @app.route("/budget")
    def budget_page() -> str:
        return render_template("budget.html", active_page="budget", categories=CATEGORIES)

    @app.get("/api/health")
    def api_health():
        return jsonify({"status": "ok", "database": active_db()}), 200

    @app.get("/api/expenses")
    def api_list_expenses():
        try:
            items = query_expenses(
                active_db(),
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
    def api_create_expense():
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            return jsonify({"error": "Request body must be valid JSON."}), 400
        try:
            created = create_expense(active_db(), payload)
            return jsonify({"expense": created, "message": "Expense added successfully."}), 201
        except (ValueError, sqlite3.IntegrityError) as exc:
            return jsonify({"error": str(exc)}), 400

    @app.get("/api/expenses/<int:expense_id>")
    def api_get_expense(expense_id: int):
        with get_connection(active_db()) as conn:
            row = conn.execute("SELECT * FROM expenses WHERE id = ?", (expense_id,)).fetchone()
        if row is None:
            return jsonify({"error": "Expense not found."}), 404
        return jsonify({"expense": row_to_expense_dict(row)}), 200

    @app.route("/api/expenses/<int:expense_id>", methods=["PUT", "PATCH"])
    def api_update_expense(expense_id: int):
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            return jsonify({"error": "Request body must be valid JSON."}), 400
        try:
            updated = update_expense(active_db(), expense_id, payload)
            if updated is None:
                return jsonify({"error": "Expense not found."}), 404
            return jsonify({"expense": updated, "message": "Expense updated successfully."}), 200
        except (ValueError, sqlite3.IntegrityError) as exc:
            return jsonify({"error": str(exc)}), 400

    @app.delete("/api/expenses/<int:expense_id>")
    def api_delete_expense(expense_id: int):
        deleted = delete_expense(active_db(), expense_id)
        if not deleted:
            return jsonify({"error": "Expense not found."}), 404
        return jsonify({"deleted": True, "id": expense_id, "message": "Expense deleted."}), 200

    @app.get("/api/expenses/export")
    def api_export_expenses_csv():
        try:
            items = query_expenses(
                active_db(),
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
    def api_get_budget():
        raw_month = request.args.get("month") or current_month_str()
        try:
            budget = get_budget_for_month(active_db(), raw_month)
            return jsonify({"budget": budget}), 200
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400

    @app.post("/api/budget")
    def api_set_budget():
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            return jsonify({"error": "Request body must be valid JSON."}), 400
        raw_month = payload.get("month_year") or payload.get("month") or current_month_str()
        raw_amount = payload.get("budget") if "budget" in payload else payload.get("amount")
        try:
            budget = set_budget_for_month(active_db(), raw_month, raw_amount)
            return jsonify({"budget": budget, "message": "Monthly budget saved."}), 200
        except (ValueError, sqlite3.IntegrityError) as exc:
            return jsonify({"error": str(exc)}), 400

    @app.get("/api/summary")
    def api_summary():
        raw_month = request.args.get("month")
        try:
            month_param = None if (not raw_month or raw_month == "all") else raw_month
            summary = compute_summary(active_db(), month_year=month_param)
            return jsonify({"summary": summary}), 200
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400

    @app.get("/api/analytics")
    def api_analytics():
        raw_month = request.args.get("month")
        try:
            month_param = None if (not raw_month or raw_month == "all") else raw_month
            analytics = get_analytics(active_db(), month_year=month_param)
            return jsonify({"analytics": analytics}), 200
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400

    return app


if __name__ == "__main__":
    flask_app = create_app()
    port = int(os.environ.get("PORT", "5000"))
    flask_app.run(host="127.0.0.1", port=port, debug=False)
