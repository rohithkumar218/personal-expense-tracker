"""Automated tests for expense CRUD, validation, filtering, analytics, and persistence."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from app import FUTURE_DATE_ERROR_MESSAGE, create_app
from database import get_connection


def get_csrf_token(client, path: str = "/login") -> str:
    """Extract CSRF token rendered in a page form."""
    resp = client.get(path)
    html = resp.get_data(as_text=True)
    marker = 'name="csrf_token" value="'
    idx = html.find(marker)
    assert idx != -1, f"CSRF token not found on {path}"
    start = idx + len(marker)
    end = html.find('"', start)
    return html[start:end]


def register_and_login_client(
    client,
    *,
    full_name: str = "Test User",
    email: str = "tester@example.com",
    password: str = "TestPass123",
) -> str:
    """Register a user and log in, returning the active session CSRF token."""
    csrf = get_csrf_token(client, "/register")
    resp = client.post(
        "/api/auth/register",
        json={
            "full_name": full_name,
            "email": email,
            "password": password,
            "confirm_password": password,
        },
        headers={"X-CSRF-Token": csrf},
    )
    assert resp.status_code == 201
    return resp.get_json()["csrf_token"]


def auth_headers(csrf_token: str) -> dict[str, str]:
    """Build JSON API headers including CSRF token."""
    return {"X-CSRF-Token": csrf_token}


@pytest.fixture()
def app_instance(tmp_path):
    """Create an isolated Flask test app backed by a temporary SQLite database."""
    db_file = tmp_path / "test_expenses.db"
    flask_app = create_app(db_path=db_file)
    flask_app.config["TESTING"] = True
    return flask_app, db_file


@pytest.fixture()
def client(app_instance):
    """Return an authenticated Flask test client for the isolated test database."""
    flask_app, _ = app_instance
    test_client = flask_app.test_client()
    csrf = register_and_login_client(test_client)
    test_client.csrf_token = csrf
    return test_client


def test_add_valid_expense(client):
    """1. Adding a valid expense persists and returns HTTP 201."""
    resp = client.post(
        "/api/expenses",
        json={
            "title": "Team Lunch",
            "amount": "245.50",
            "category": "Food",
            "expense_date": "2026-12-08",
            "description": "Client lunch near office",
        },
        headers=auth_headers(client.csrf_token),
    )
    assert resp.status_code == 201
    data = resp.get_json()
    assert data["expense"]["title"] == "Team Lunch"
    assert data["expense"]["amount"] == 245.5
    assert data["expense"]["amount_paise"] == 24550
    assert data["expense"]["category"] == "Food"
    assert data["expense"]["expense_date"] == "2026-12-08"
    assert data["expense"]["description"] == "Client lunch near office"


@pytest.mark.parametrize("bad_amount", [0, 0.0, "0", "-50", -12.75, "-0.01", "abc", None])
def test_reject_zero_and_negative_amounts(client, bad_amount):
    """2. Reject zero, negative, or non-numeric expense amounts."""
    resp = client.post(
        "/api/expenses",
        json={
            "title": "Invalid Amount Item",
            "amount": bad_amount,
            "category": "Food",
            "expense_date": "2026-12-08",
        },
        headers=auth_headers(client.csrf_token),
    )
    assert resp.status_code == 400
    assert "error" in resp.get_json()


@pytest.mark.parametrize("bad_title", ["", "   ", "\t\n", None])
def test_reject_empty_expense_titles(client, bad_title):
    """3. Reject empty or whitespace-only expense titles."""
    resp = client.post(
        "/api/expenses",
        json={
            "title": bad_title,
            "amount": 100,
            "category": "Others",
            "expense_date": "2026-12-08",
        },
        headers=auth_headers(client.csrf_token),
    )
    assert resp.status_code == 400
    assert "error" in resp.get_json()


@pytest.mark.parametrize("bad_category", ["InvalidCat", "Groceries", "food", "", None])
def test_reject_invalid_categories(client, bad_category):
    """4. Reject categories outside the six predefined categories."""
    resp = client.post(
        "/api/expenses",
        json={
            "title": "Category Check",
            "amount": 150,
            "category": bad_category,
            "expense_date": "2026-12-08",
        },
        headers=auth_headers(client.csrf_token),
    )
    assert resp.status_code == 400
    assert "error" in resp.get_json()


@pytest.mark.parametrize("bad_date", ["2026-02-30", "2026-13-01", "08-12-2026", "not-a-date", ""])
def test_reject_invalid_dates(client, bad_date):
    """5. Reject malformed or non-existent calendar dates."""
    resp = client.post(
        "/api/expenses",
        json={
            "title": "Date Check",
            "amount": 120,
            "category": "Travel",
            "expense_date": bad_date,
        },
        headers=auth_headers(client.csrf_token),
    )
    assert resp.status_code == 400
    assert "error" in resp.get_json()


def test_edit_expense_without_creating_duplicates(client):
    """6. Editing an expense updates in-place without creating duplicate rows."""
    created_resp = client.post(
        "/api/expenses",
        json={
            "title": "Metro Card Recharge",
            "amount": 500,
            "category": "Travel",
            "expense_date": "2026-12-02",
        },
        headers=auth_headers(client.csrf_token),
    )
    expense_id = created_resp.get_json()["expense"]["id"]

    put_resp = client.put(
        f"/api/expenses/{expense_id}",
        json={
            "title": "Metro Card Top-up",
            "amount": 650,
            "category": "Travel",
            "expense_date": "2026-12-03",
            "description": "Updated top-up",
        },
        headers=auth_headers(client.csrf_token),
    )
    assert put_resp.status_code == 200
    updated = put_resp.get_json()["expense"]
    assert updated["id"] == expense_id
    assert updated["title"] == "Metro Card Top-up"
    assert updated["amount"] == 650.0

    all_resp = client.get("/api/expenses")
    assert all_resp.status_code == 200
    assert all_resp.get_json()["count"] == 1


def test_delete_expense_and_verify_updated_summaries(client):
    """7. Deleting an expense removes it and updates totals and analytics."""
    e1 = client.post(
        "/api/expenses",
        json={"title": "Snacks", "amount": 200, "category": "Food", "expense_date": "2026-12-04"},
        headers=auth_headers(client.csrf_token),
    ).get_json()["expense"]
    e2 = client.post(
        "/api/expenses",
        json={"title": "Book", "amount": 400, "category": "Shopping", "expense_date": "2026-12-05"},
        headers=auth_headers(client.csrf_token),
    ).get_json()["expense"]

    del_resp = client.delete(f"/api/expenses/{e1['id']}", headers=auth_headers(client.csrf_token))
    assert del_resp.status_code == 200

    remaining = client.get("/api/expenses").get_json()["expenses"]
    assert [x["id"] for x in remaining] == [e2["id"]]

    summary = client.get("/api/summary?month=2026-12").get_json()["summary"]
    assert summary["total_expenses"] == 1
    assert summary["total_spent"] == 400.0
    assert summary["category_totals"]["Food"] == 0.0
    assert summary["category_totals"]["Shopping"] == 400.0


def test_search_and_combined_filters(client):
    """8, 9, 10. Search by title, filter by category, and filter by date range together."""
    entries = [
        {"title": "Morning Coffee", "amount": 120, "category": "Food", "expense_date": "2026-12-01"},
        {"title": "Evening Coffee", "amount": 150, "category": "Food", "expense_date": "2026-12-07"},
        {"title": "Coffee Mug", "amount": 300, "category": "Shopping", "expense_date": "2026-12-05"},
        {"title": "Train Ticket", "amount": 450, "category": "Travel", "expense_date": "2026-12-06"},
    ]
    for item in entries:
        assert client.post("/api/expenses", json=item, headers=auth_headers(client.csrf_token)).status_code == 201

    search_res = client.get("/api/expenses?search=coffee")
    assert search_res.get_json()["count"] == 3

    cat_res = client.get("/api/expenses?category=Food")
    assert cat_res.get_json()["count"] == 2

    date_res = client.get("/api/expenses?start_date=2026-12-03&end_date=2026-12-08")
    assert date_res.get_json()["count"] == 3

    combo_res = client.get(
        "/api/expenses?category=Food&search=coffee&start_date=2026-12-05&end_date=2026-12-08"
    )
    combo_data = combo_res.get_json()
    assert combo_data["count"] == 1
    assert combo_data["expenses"][0]["title"] == "Evening Coffee"


def test_decimal_monetary_calculations(client):
    """11. Decimal / paise arithmetic avoids floating-point drift."""
    for item in [
        {"title": "Item A", "amount": "0.10", "category": "Others", "expense_date": "2026-12-01"},
        {"title": "Item B", "amount": "0.20", "category": "Others", "expense_date": "2026-12-02"},
        {"title": "Item C", "amount": "19.99", "category": "Shopping", "expense_date": "2026-12-03"},
    ]:
        assert client.post("/api/expenses", json=item, headers=auth_headers(client.csrf_token)).status_code == 201

    summary = client.get("/api/summary?month=2026-12").get_json()["summary"]
    assert summary["total_spent_paise"] == 2029
    assert summary["total_spent"] == 20.29
    assert summary["category_totals"]["Others"] == 0.3


def test_database_persistence_across_app_restarts(app_instance):
    """12. Data written to SQLite persists across separate Flask app instances."""
    _, db_file = app_instance
    app_one = create_app(db_path=db_file)
    client_one = app_one.test_client()
    csrf_one = register_and_login_client(
        client_one,
        full_name="Persist User",
        email="persist@example.com",
        password="PersistPass123",
    )

    post_res = client_one.post(
        "/api/expenses",
        json={
            "title": "Electricity Bill",
            "amount": 1450,
            "category": "Bills",
            "expense_date": "2026-12-07",
        },
        headers=auth_headers(csrf_one),
    )
    assert post_res.status_code == 201
    budget_res = client_one.post(
        "/api/budget",
        json={"month_year": "2026-12", "budget": 5000},
        headers=auth_headers(csrf_one),
    )
    assert budget_res.status_code == 200

    # Simulate restart with a fresh Flask application bound to the same SQLite file
    app_two = create_app(db_path=db_file)
    client_two = app_two.test_client()
    login_csrf = get_csrf_token(client_two, "/login")
    login_resp = client_two.post(
        "/api/auth/login",
        json={"email": "persist@example.com", "password": "PersistPass123"},
        headers={"X-CSRF-Token": login_csrf},
    )
    assert login_resp.status_code == 200

    expenses_after = client_two.get("/api/expenses").get_json()["expenses"]
    assert len(expenses_after) == 1
    assert expenses_after[0]["title"] == "Electricity Bill"

    summary_after = client_two.get("/api/summary?month=2026-12").get_json()["summary"]
    assert summary_after["total_spent"] == 1450.0
    assert summary_after["monthly_budget"] == 5000.0
    assert summary_after["remaining_budget"] == 3550.0

    with get_connection(db_file) as conn:
        count_row = conn.execute("SELECT COUNT(*) AS c FROM expenses").fetchone()
        assert count_row["c"] == 1


def test_future_and_valid_past_or_today_dates_on_create_and_edit(client):
    """Verify past and today dates succeed while future dates fail on create and edit."""
    today_str = date.today().isoformat()
    past_str = (date.today() - timedelta(days=3)).isoformat()
    future_str = (date.today() + timedelta(days=1)).isoformat()

    # Adding an expense with a past date succeeds
    past_resp = client.post(
        "/api/expenses",
        json={
            "title": "Past Expense",
            "amount": 180,
            "category": "Food",
            "expense_date": past_str,
        },
        headers=auth_headers(client.csrf_token),
    )
    assert past_resp.status_code == 201
    created_expense = past_resp.get_json()["expense"]
    assert created_expense["expense_date"] == past_str

    # Adding an expense with today's date succeeds
    today_resp = client.post(
        "/api/expenses",
        json={
            "title": "Today Expense",
            "amount": 220,
            "category": "Travel",
            "expense_date": today_str,
        },
        headers=auth_headers(client.csrf_token),
    )
    assert today_resp.status_code == 201
    assert today_resp.get_json()["expense"]["expense_date"] == today_str

    # Adding an expense with a future date fails with HTTP 400 and exact message
    future_create_resp = client.post(
        "/api/expenses",
        json={
            "title": "Future Expense",
            "amount": 300,
            "category": "Entertainment",
            "expense_date": future_str,
        },
        headers=auth_headers(client.csrf_token),
    )
    assert future_create_resp.status_code == 400
    assert future_create_resp.get_json()["error"] == FUTURE_DATE_ERROR_MESSAGE

    # Editing an expense to a future date fails with HTTP 400 and leaves record unchanged
    future_edit_resp = client.put(
        f"/api/expenses/{created_expense['id']}",
        json={
            "title": "Past Expense",
            "amount": 180,
            "category": "Food",
            "expense_date": future_str,
        },
        headers=auth_headers(client.csrf_token),
    )
    assert future_edit_resp.status_code == 400
    assert future_edit_resp.get_json()["error"] == FUTURE_DATE_ERROR_MESSAGE

    # Editing an expense to another valid past date succeeds
    updated_past_str = (date.today() - timedelta(days=1)).isoformat()
    valid_edit_resp = client.put(
        f"/api/expenses/{created_expense['id']}",
        json={
            "title": "Updated Past Expense",
            "amount": 210,
            "category": "Food",
            "expense_date": updated_past_str,
        },
        headers=auth_headers(client.csrf_token),
    )
    assert valid_edit_resp.status_code == 200
    assert valid_edit_resp.get_json()["expense"]["expense_date"] == updated_past_str
    assert valid_edit_resp.get_json()["expense"]["amount"] == 210.0
