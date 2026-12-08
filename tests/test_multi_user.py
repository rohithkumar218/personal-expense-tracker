"""Multi-user authentication, isolation, CSRF, migration, and regression tests."""

from __future__ import annotations

import pytest

from app import create_app
from database import assign_unassigned_records_to_user, get_connection, utc_now_iso


@pytest.fixture()
def multi_user_app(tmp_path):
    """Create a Flask app backed by an isolated temporary SQLite database."""
    db_file = tmp_path / "multi_user_test.db"
    flask_app = create_app(db_path=db_file)
    flask_app.config["TESTING"] = True
    return flask_app, db_file


def _get_csrf(client, path: str = "/login") -> str:
    resp = client.get(path)
    html = resp.get_data(as_text=True)
    marker = 'name="csrf_token" value="'
    idx = html.find(marker)
    assert idx != -1, f"CSRF token not found on {path}"
    start = idx + len(marker)
    end = html.find('"', start)
    return html[start:end]


def _register_and_login(client, full_name: str, email: str, password: str) -> str:
    csrf = _get_csrf(client, "/register")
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


def _login(client, email: str, password: str) -> str:
    csrf = _get_csrf(client, "/login")
    resp = client.post(
        "/api/auth/login",
        json={"email": email, "password": password},
        headers={"X-CSRF-Token": csrf},
    )
    assert resp.status_code == 200
    return resp.get_json()["csrf_token"]


def test_registration_duplicate_email_and_password_hashing(multi_user_app):
    """Test user registration, duplicate email rejection, and non-plaintext password hash."""
    flask_app, db_file = multi_user_app
    client = flask_app.test_client()

    csrf = _get_csrf(client, "/register")
    ok_resp = client.post(
        "/api/auth/register",
        json={
            "full_name": "Alice User",
            "email": "ALICE@Example.COM",
            "password": "Password123",
            "confirm_password": "Password123",
        },
        headers={"X-CSRF-Token": csrf},
    )
    assert ok_resp.status_code == 201
    user = ok_resp.get_json()["user"]
    assert user["email"] == "alice@example.com"
    assert "password_hash" not in user

    with get_connection(db_file) as conn:
        row = conn.execute("SELECT password_hash FROM users WHERE id = ?", (user["id"],)).fetchone()
        assert row is not None
        assert row["password_hash"] != "Password123"
        assert "Password123" not in row["password_hash"]

    dup_resp = client.post(
        "/api/auth/register",
        json={
            "full_name": "Alice Duplicate",
            "email": "alice@example.com",
            "password": "Password123",
            "confirm_password": "Password123",
        },
        headers={"X-CSRF-Token": ok_resp.get_json()["csrf_token"]},
    )
    assert dup_resp.status_code == 400


def test_login_logout_and_unauthenticated_access_blocked(multi_user_app):
    """Test login success/failure, logout clearing session, and unauthenticated redirects/401s."""
    flask_app, _ = multi_user_app
    client = flask_app.test_client()

    _register_and_login(client, "Bob User", "bob@example.com", "SecretPass99")

    csrf_me = _get_csrf(client, "/")
    logout_resp = client.post("/api/auth/logout", headers={"X-CSRF-Token": csrf_me})
    assert logout_resp.status_code == 200

    dash_unauth = client.get("/")
    assert dash_unauth.status_code == 302
    assert "/login" in dash_unauth.headers["Location"]

    assert client.get("/api/expenses").status_code == 401
    assert client.get("/api/summary").status_code == 401
    assert client.get("/api/analytics").status_code == 401
    assert client.get("/api/budget").status_code == 401
    assert client.get("/api/expenses/export").status_code == 401

    bad_login = client.post(
        "/api/auth/login",
        json={"email": "bob@example.com", "password": "WrongPassword1"},
        headers={"X-CSRF-Token": _get_csrf(client, "/login")},
    )
    assert bad_login.status_code == 401

    good_csrf = _login(client, "bob@example.com", "SecretPass99")
    assert good_csrf
    assert client.get("/api/expenses").status_code == 200


def test_csrf_required_on_state_changing_api_requests(multi_user_app):
    """Test state-changing API requests without valid CSRF token are rejected."""
    flask_app, _ = multi_user_app
    client = flask_app.test_client()
    _register_and_login(client, "Cara User", "cara@example.com", "TokenPass12")

    no_csrf = client.post(
        "/api/expenses",
        json={"title": "No CSRF Expense", "amount": 100, "category": "Food", "expense_date": "2026-12-08"},
    )
    assert no_csrf.status_code == 403


def test_two_user_isolation_expenses_budgets_analytics_csv_and_idor(multi_user_app):
    """Verify strict per-user isolation across expenses, budgets, summaries, analytics, CSV, and IDOR."""
    flask_app, _ = multi_user_app
    client_a = flask_app.test_client()
    client_b = flask_app.test_client()

    csrf_a = _register_and_login(client_a, "User A", "usera@example.com", "UserAPass123")
    csrf_b = _register_and_login(client_b, "User B", "userb@example.com", "UserBPass123")

    # User A sets budget 5000 and adds expenses (including forged user_id in payload)
    assert (
        client_a.post(
            "/api/budget",
            json={"month_year": "2026-12", "budget": 5000, "user_id": 999},
            headers={"X-CSRF-Token": csrf_a},
        ).status_code
        == 200
    )
    exp_a1 = client_a.post(
        "/api/expenses",
        json={
            "title": "Alice Grocery",
            "amount": 1500,
            "category": "Food",
            "expense_date": "2026-12-04",
            "description": "Private A item",
            "user_id": 999,
        },
        headers={"X-CSRF-Token": csrf_a},
    ).get_json()["expense"]
    exp_a2 = client_a.post(
        "/api/expenses",
        json={
            "title": "Alice Flight",
            "amount": 2500,
            "category": "Travel",
            "expense_date": "2026-12-06",
        },
        headers={"X-CSRF-Token": csrf_a},
    ).get_json()["expense"]

    # User B sets budget 2000 and adds a single expense of 600
    assert (
        client_b.post(
            "/api/budget",
            json={"month_year": "2026-12", "budget": 2000},
            headers={"X-CSRF-Token": csrf_b},
        ).status_code
        == 200
    )
    exp_b1 = client_b.post(
        "/api/expenses",
        json={
            "title": "Bob Coffee",
            "amount": 600,
            "category": "Food",
            "expense_date": "2026-12-05",
        },
        headers={"X-CSRF-Token": csrf_b},
    ).get_json()["expense"]

    # Expense lists are isolated
    list_a = client_a.get("/api/expenses").get_json()["expenses"]
    list_b = client_b.get("/api/expenses").get_json()["expenses"]
    assert [e["id"] for e in list_a] == [exp_a2["id"], exp_a1["id"]]
    assert [e["id"] for e in list_b] == [exp_b1["id"]]

    # User B cannot view, edit, or delete User A's expense (returns 404)
    assert client_b.get(f"/api/expenses/{exp_a1['id']}").status_code == 404
    assert (
        client_b.put(
            f"/api/expenses/{exp_a1['id']}",
            json={"title": "Hacked Title", "amount": 1, "category": "Food", "expense_date": "2026-12-04"},
            headers={"X-CSRF-Token": csrf_b},
        ).status_code
        == 404
    )
    assert client_b.delete(f"/api/expenses/{exp_a1['id']}", headers={"X-CSRF-Token": csrf_b}).status_code == 404

    # User A's expense remains untouched
    still_a1 = client_a.get(f"/api/expenses/{exp_a1['id']}").get_json()["expense"]
    assert still_a1["title"] == "Alice Grocery"
    assert still_a1["amount"] == 1500.0

    # Summaries and budgets are separate
    sum_a = client_a.get("/api/summary?month=2026-12").get_json()["summary"]
    sum_b = client_b.get("/api/summary?month=2026-12").get_json()["summary"]
    assert sum_a["total_spent"] == 4000.0
    assert sum_a["monthly_budget"] == 5000.0
    assert sum_a["remaining_budget"] == 1000.0

    assert sum_b["total_spent"] == 600.0
    assert sum_b["monthly_budget"] == 2000.0
    assert sum_b["remaining_budget"] == 1400.0

    # Analytics are isolated
    ana_b = client_b.get("/api/analytics?month=2026-12").get_json()["analytics"]
    assert ana_b["total_spent"] == 600.0
    assert ana_b["category_amounts"][0] == 600.0
    assert ana_b["category_amounts"][1] == 0.0

    # CSV export contains only the logged-in user's records
    csv_b = client_b.get("/api/expenses/export").get_data(as_text=True)
    assert "Bob Coffee" in csv_b
    assert "Alice Grocery" not in csv_b
    assert "Alice Flight" not in csv_b


def test_explicit_historical_record_migration_with_backup(multi_user_app, tmp_path):
    """Verify init_db does not auto-assign NULL user_id rows and explicit migration assigns them."""
    flask_app, db_file = multi_user_app
    client = flask_app.test_client()
    _register_and_login(client, "Owner Account", "owner@example.com", "OwnerPass123")

    now = utc_now_iso()
    with get_connection(db_file) as conn:
        conn.execute(
            """
            INSERT INTO expenses (user_id, title, amount_paise, category, expense_date, description, created_at, updated_at)
            VALUES (NULL, ?, ?, ?, ?, ?, ?, ?)
            """,
            ("Legacy Rent", 850000, "Bills", "2026-11-01", "Pre-auth record", now, now),
        )
        conn.execute(
            """
            INSERT INTO monthly_budgets (user_id, month_year, budget_paise, created_at, updated_at)
            VALUES (NULL, ?, ?, ?, ?)
            """,
            ("2026-11", 1500000, now, now),
        )
        conn.commit()

    # Before explicit migration, authenticated user does not see unassigned NULL user_id rows
    assert client.get("/api/expenses?month=2026-11").get_json()["count"] == 0

    # Missing target user raises ValueError
    with pytest.raises(ValueError):
        assign_unassigned_records_to_user(db_file, "missing@example.com", create_backup=False)

    # Explicit migration creates backup and assigns unassigned records to verified owner
    backup_dir = tmp_path / "backups"
    result = assign_unassigned_records_to_user(
        db_file,
        "owner@example.com",
        create_backup=True,
        backup_dir=backup_dir,
    )
    assert result["expenses_assigned"] == 1
    assert result["budgets_assigned"] == 1
    assert result["backup_path"] is not None

    nov_expenses = client.get("/api/expenses?month=2026-11").get_json()["expenses"]
    assert [e["title"] for e in nov_expenses] == ["Legacy Rent"]
    nov_summary = client.get("/api/summary?month=2026-11").get_json()["summary"]
    assert nov_summary["total_spent"] == 8500.0
    assert nov_summary["monthly_budget"] == 15000.0
    assert nov_summary["remaining_budget"] == 6500.0
