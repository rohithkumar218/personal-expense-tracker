"""Automated tests for monthly budget calculations, empty states, and assessment scenarios."""

from __future__ import annotations

import pytest

from app import create_app
from tests.test_expenses import auth_headers, register_and_login_client


def _make_client(tmp_path, db_name: str, email: str = "budget_tester@example.com"):
    """Build an authenticated Flask test client backed by a unique temporary SQLite database."""
    db_file = tmp_path / db_name
    flask_app = create_app(db_path=db_file)
    flask_app.config["TESTING"] = True
    test_client = flask_app.test_client()
    csrf = register_and_login_client(test_client, full_name="Budget Tester", email=email, password="BudgetPass123")
    test_client.csrf_token = csrf
    return test_client


def _seed_official_assessment_data(client, month_prefix: str = "2026-12"):
    """Set ₹5,000 monthly budget and seed the five official assessment expenses."""
    budget_resp = client.post(
        "/api/budget",
        json={"month_year": month_prefix, "budget": 5000},
        headers=auth_headers(client.csrf_token),
    )
    assert budget_resp.status_code == 200

    initial_expenses = [
        {"title": "Lunch", "category": "Food", "amount": 250, "expense_date": f"{month_prefix}-01"},
        {"title": "Bus Pass", "category": "Travel", "amount": 800, "expense_date": f"{month_prefix}-02"},
        {
            "title": "Movie",
            "category": "Entertainment",
            "amount": 350,
            "expense_date": f"{month_prefix}-03",
        },
        {
            "title": "Groceries",
            "category": "Food",
            "amount": 1200,
            "expense_date": f"{month_prefix}-04",
        },
        {"title": "Internet", "category": "Bills", "amount": 700, "expense_date": f"{month_prefix}-05"},
    ]

    created = []
    for exp in initial_expenses:
        resp = client.post("/api/expenses", json=exp, headers=auth_headers(client.csrf_token))
        assert resp.status_code == 201
        created.append(resp.get_json()["expense"])
    return created


def test_meaningful_empty_state_responses(tmp_path):
    """Verify empty expenses list, zero totals, and no highest category when DB is empty."""
    client = _make_client(tmp_path, "empty_state.db")

    tx_res = client.get("/api/expenses")
    assert tx_res.status_code == 200
    assert tx_res.get_json()["expenses"] == []
    assert tx_res.get_json()["count"] == 0

    sum_res = client.get("/api/summary?month=2026-12")
    assert sum_res.status_code == 200
    summary = sum_res.get_json()["summary"]
    assert summary["total_spent"] == 0.0
    assert summary["total_expenses"] == 0
    assert summary["highest_category"] is None
    assert summary["budget_exceeded"] is False
    assert summary["recent_expenses"] == []


def test_monthly_budget_and_negative_remaining_when_exceeded(tmp_path):
    """Verify remaining budget becomes negative and budget_exceeded turns True over limit."""
    client = _make_client(tmp_path, "budget_exceeded.db")
    assert (
        client.post(
            "/api/budget",
            json={"month_year": "2026-12", "budget": 1000},
            headers=auth_headers(client.csrf_token),
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/api/expenses",
            json={"title": "Dinner", "category": "Food", "amount": 1250, "expense_date": "2026-12-08"},
            headers=auth_headers(client.csrf_token),
        ).status_code
        == 201
    )

    summary = client.get("/api/summary?month=2026-12").get_json()["summary"]
    assert summary["monthly_budget"] == 1000.0
    assert summary["total_spent"] == 1250.0
    assert summary["remaining_budget"] == -250.0
    assert summary["remaining_budget_formatted"] == "-₹250"
    assert summary["budget_exceeded"] is True


def test_official_initial_state_calculations(tmp_path):
    """Official baseline: ₹5,000 budget and 5 initial expenses."""
    client = _make_client(tmp_path, "official_initial.db")
    _seed_official_assessment_data(client, "2026-12")

    summary = client.get("/api/summary?month=2026-12").get_json()["summary"]
    assert summary["total_spent"] == 3300.0
    assert summary["remaining_budget"] == 1700.0
    assert summary["total_expenses"] == 5
    assert summary["category_totals"]["Food"] == 1450.0
    assert summary["category_totals"]["Travel"] == 800.0
    assert summary["category_totals"]["Entertainment"] == 350.0
    assert summary["category_totals"]["Bills"] == 700.0
    assert summary["highest_category"] == "Food"
    assert summary["budget_exceeded"] is False


def test_official_scenario_1_edit_lunch_to_300(tmp_path):
    """Scenario 1: Edit Lunch from ₹250 to ₹300 -> total ₹3,350, remaining ₹1,650, Food ₹1,500."""
    client = _make_client(tmp_path, "official_s1.db")
    created = _seed_official_assessment_data(client, "2026-12")
    lunch = next(item for item in created if item["title"] == "Lunch")

    update_resp = client.put(
        f"/api/expenses/{lunch['id']}",
        json={
            "title": "Lunch",
            "category": "Food",
            "amount": 300,
            "expense_date": lunch["expense_date"],
        },
        headers=auth_headers(client.csrf_token),
    )
    assert update_resp.status_code == 200

    summary = client.get("/api/summary?month=2026-12").get_json()["summary"]
    assert summary["total_spent"] == 3350.0
    assert summary["remaining_budget"] == 1650.0
    assert summary["category_totals"]["Food"] == 1500.0


def test_official_scenario_2_delete_movie(tmp_path):
    """Scenario 2: Delete Movie (₹350) from ₹3,300 baseline -> total ₹2,950, remaining ₹2,050, count 4."""
    client = _make_client(tmp_path, "official_s2.db")
    created = _seed_official_assessment_data(client, "2026-12")
    movie = next(item for item in created if item["title"] == "Movie")

    del_resp = client.delete(f"/api/expenses/{movie['id']}", headers=auth_headers(client.csrf_token))
    assert del_resp.status_code == 200

    summary = client.get("/api/summary?month=2026-12").get_json()["summary"]
    assert summary["total_spent"] == 2950.0
    assert summary["remaining_budget"] == 2050.0
    assert summary["total_expenses"] == 4


def test_official_scenario_3_add_3000_expense_exceeds_budget(tmp_path):
    """Scenario 3: Add ₹3,000 expense to ₹3,300 baseline -> total ₹6,300, remaining -₹1,300, exceeded True."""
    client = _make_client(tmp_path, "official_s3.db")
    _seed_official_assessment_data(client, "2026-12")

    add_resp = client.post(
        "/api/expenses",
        json={
            "title": "Weekend Trip",
            "category": "Travel",
            "amount": 3000,
            "expense_date": "2026-12-06",
        },
        headers=auth_headers(client.csrf_token),
    )
    assert add_resp.status_code == 201

    summary = client.get("/api/summary?month=2026-12").get_json()["summary"]
    assert summary["total_spent"] == 6300.0
    assert summary["remaining_budget"] == -1300.0
    assert summary["remaining_budget_formatted"] == "-₹1,300"
    assert summary["budget_exceeded"] is True
