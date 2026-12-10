## Expense Tracker — Personal Expense Tracker

A full-stack personal expense tracking and monthly budget management web application built for the **INU Technology Solutions** fresher technical assessment using **Python (Flask)**, **SQLite**, **HTML5/CSS3/JavaScript**, **Chart.js**, and **Lucide Icons**.

## Project Overview

Expense Tracker helps users record daily expenses, categorize spending across six predefined categories, monitor a calendar-month budget, detect budget overruns with negative remaining balances, and inspect category and monthly trends through interactive charts. All expense and budget records are persisted in SQLite on the backend rather than browser `localStorage`.

## Main Features

* **Dashboard Overview (`/`)**: Displays total spent, total number of expenses, monthly budget, remaining budget (including negative values when exceeded), monthly budget progress bar, highest spending category, category spending strip, Chart.js category doughnut chart, Chart.js monthly spending bar chart, and recent transactions ordered newest first.
* **Expense Management (`/transactions`)**: Full create, read, update, and delete workflows (`POST`, `GET`, `PUT`/`PATCH`, `DELETE`) with add/edit modal validation, confirmation dialog before deletion, CSV export (`/api/expenses/export`), and sorting by date or amount.
* **Predefined Categories**: `Food`, `Travel`, `Shopping`, `Bills`, `Entertainment`, and `Others` with distinct category badges and chart colors.
* **Search & Filtering**: Search by expense title and filter by category or date range (`start_date` and `end_date`), working together cleanly.
* **Monthly Budget Tracking (`/budget`)**: Set or update a monthly budget (`YYYY-MM`), view utilization and remaining balance, and surface a budget-exceeded warning banner and status indicator when spending surpasses the budget.
* **Light & Dark Theme + Responsive UI**: Light theme by default with a persistent dark mode toggle (`localStorage`) and responsive layouts across desktop, tablet, and mobile viewports.

## Technologies Used & Reasons

* **Python 3 & Flask**: Lightweight, explicit backend routing, clean separation of business logic and REST-like JSON endpoints, and straightforward integration with `pytest` and `sqlite3` without unnecessary framework overhead.
* **SQLite (`sqlite3`)**: Zero-configuration embedded relational database suitable for local persistence with SQL `CHECK` and `UNIQUE` constraints and parameterized queries.
* **HTML5, CSS3 & Vanilla JavaScript**: Direct DOM control, custom CSS variables for light/dark themes, responsive grid/flexbox layouts, and modal/toast interactions without build-tool complexity.
* **Chart.js**: Standard canvas charting for the category-wise doughnut chart and monthly spending bar chart that redraw dynamically after CRUD operations.
* **Lucide Icons**: Crisp, consistent UI icons across navigation, KPI cards, forms, and action buttons.

## Architecture

The backend separates database initialization and monetary helpers (`database.py`) from validation, CRUD/query operations, budget/analytics aggregation, and Flask routes (`app.py`). Monetary values are validated and stored as integer **paise** (`amount_paise`, `budget_paise`) using Python's `Decimal` with `ROUND_HALF_UP` to avoid IEEE-754 floating-point rounding drift. The frontend consists of Jinja2 templates (`base.html`, `dashboard.html`, `transactions.html`, `budget.html`), `static/css/style.css`, and `static/js/app.js` communicating with Flask JSON endpoints.
## Installation Instructions (Windows)

### 1. Virtual Environment Setup
```powershell
cd "C:\Users\rohit\Desktop\Personal Expense Tracker"
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

### 2. Dependency Installation
```powershell
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

### 3. Application Startup
```powershell
python app.py
```
By default, Flask starts listening on `127.0.0.1:5000` and initializes the SQLite database at `database/expenses.db`. You can also set `EXPENSE_TRACKER_DB` to point to a custom database path.

### 4. Running Automated Tests
```powershell
python -m pytest -v
```

## Database Design

SQLite (`database/expenses.db`) stores two tables:

* **`expenses`**: `id` (`INTEGER PRIMARY KEY AUTOINCREMENT`), `title` (`TEXT NOT NULL`, non-empty trimmed check), `amount_paise` (`INTEGER NOT NULL CHECK(amount_paise > 0)`), `category` (`TEXT NOT NULL` constrained to the six allowed categories), `expense_date` (`TEXT NOT NULL`, `YYYY-MM-DD`), `description` (`TEXT NOT NULL DEFAULT ''`), `created_at` (`TEXT NOT NULL`), and `updated_at` (`TEXT NOT NULL`), plus indexes on `(expense_date DESC, id DESC)` and `category`.
* **`monthly_budgets`**: `id` (`INTEGER PRIMARY KEY AUTOINCREMENT`), `month_year` (`TEXT NOT NULL UNIQUE`, `YYYY-MM`), `budget_paise` (`INTEGER NOT NULL CHECK(budget_paise > 0)`), `created_at` (`TEXT NOT NULL`), and `updated_at` (`TEXT NOT NULL`).
## Project Folder Structure

```text
Personal Expense Tracker/
├── app.py
├── database.py
├── requirements.txt
├── .gitignore
├── README.md
├── database/
├── templates/
│   ├── base.html
│   ├── dashboard.html
│   ├── transactions.html
│   └── budget.html
├── static/
│   ├── css/
│   │   └── style.css
│   └── js/
│       └── app.js
├── tests/
│   ├── test_expenses.py
│   └── test_budget.py
└── screenshots/
```

## Independent-Thinking Questions & Answers

### 1. What assumptions did you make while developing the application?
We assumed single-user local usage on a desktop or mobile browser without multi-account authentication, calendar months formatted as `YYYY-MM`, Indian Rupee (`INR` / `₹`) display formatting with up to two decimal places (`0.01` rupee / 1 paise precision), and budget calculations scoped to a selected calendar month while the monthly bar chart summarizes recorded spending across calendar months.

### 2. How would you handle a user entering the same expense twice?
Rather than silently dropping entries—since two legitimate expenses can share the same title and amount on the same day (such as two separate coffee purchases)—I would surface a non-blocking duplicate hint in the UI when an expense matches an existing title, amount, and date, allowing the user to confirm or cancel. On the backend, I would keep explicit user creation allowed while optionally supporting an idempotency key for accidental double-submits or network retries.

### 3. What should happen when the monthly budget is reduced below the amount already spent?
The new budget should still be saved for that `YYYY-MM` month, remaining budget should immediately recalculate as `budget - total_spent` (producing a negative value when spent exceeds the reduced budget), and the budget-exceeded warning banner and status badge should appear so the user sees the overrun clearly without deleting historical expenses.

### 4. What would you improve if you had another two days?
With two additional days, I would add end-to-end browser tests in Playwright or Puppeteer to verify DOM rendering and Chart.js canvases automatically, add category-level budget targets alongside the monthly budget, add pagination or date-range quick presets on `/transactions`, and add a clear-filters / export feedback indicator.

### 5. What was the most challenging part, and how did you resolve it?
Keeping monetary calculations exact across JSON serialization, SQLite storage, and summary/budget comparisons without floating-point drift was the most important engineering detail. Converting validated decimal inputs into integer paise (`amount_paise` and `budget_paise`) using Python `Decimal` (`ROUND_HALF_UP`) and deriving remaining balance and overspend flags directly from integer paise before converting back for display kept totals and negative remainders exact.

## Features Completed & Known Limitations

* **Features Completed**: Expense CRUD (`POST`, `GET`, `PUT`/`PATCH`, `DELETE`), validation on frontend and backend, six predefined categories, search and combined category + date-range filtering, monthly budget setup and overspend warning with negative remaining budget, Chart.js category doughnut and monthly bar charts, CSV export, light/dark theme toggle, responsive layout, and automated `pytest` tests.
* **Known Limitations**: No user authentication or multi-user isolation; browser-based end-to-end tests are not yet bundled in `tests/`; external CDN assets (Chart.js and Lucide) require network access when rendering icons and charts in a browser.

## Testing Instructions & Actual Results

Run the automated test suite from the project root:

```powershell
python -m pytest -v
```

### Actual `pytest` Execution Result
* **Command**: `python -m pytest -v`
* **Result**: **34 passed in 2.56s** (`tests/test_budget.py` and `tests/test_expenses.py`).

### Official Assessment Scenario Calculations (₹5,000 Monthly Budget)
Initial five expenses (`Lunch` Food ₹250, `Bus Pass` Travel ₹800, `Movie` Entertainment ₹350, `Groceries` Food ₹1,200, `Internet` Bills ₹700):
* **Initial state**: Total spending = **₹3,300**, remaining budget = **₹1,700**, total expenses = **5**, Food = **₹1,450**, Travel = **₹800**, Entertainment = **₹350**, Bills = **₹700**, highest spending category = **Food**.
* **Scenario 1 (Edit Lunch from ₹250 to ₹300)**: Total spending = **₹3,350**, remaining budget = **₹1,650**, Food = **₹1,500**.
* **Scenario 2 (Delete Movie of ₹350 from initial ₹3,300)**: Total spending = **₹2,950**, remaining budget = **₹2,050**, total expenses = **4**.
* **Scenario 3 (Add ₹3,000 expense to initial ₹3,300)**: Total spending = **₹6,300**, remaining budget = **-₹1,300**, budget-exceeded warning active.

### Official Assessment Scenario Calculations (₹5,000 Monthly Budget)
For the ₹5,000 monthly budget and five initial expenses (`Lunch` Food ₹250, `Bus Pass` Travel ₹800, `Movie` Entertainment ₹350, `Groceries` Food ₹1,200, `Internet` Bills ₹700):
* **Initial state**: Total spending = **₹3,300**, remaining budget = **₹1,700**, total expenses = **5**, Food = **₹1,450**, Travel = **₹800**, Entertainment = **₹350**, Bills = **₹700**, highest spending category = **Food**.
* **Scenario 1 (Edit Lunch from ₹250 to ₹300)**: Total spending = **₹3,350**, remaining budget = **₹1,650**, Food = **₹1,500**.
* **Scenario 2 (Delete Movie of ₹350 from initial ₹3,300)**: Total spending = **₹2,950**, remaining budget = **₹2,050**, total expenses = **4**.
* **Scenario 3 (Add ₹3,000 expense to initial ₹3,300)**: Total spending = **₹6,300**, remaining budget = **-₹1,300**, budget-exceeded warning active.

## AI Tools Usage

This project was developed primarily with AI assistance for scaffolding the application structure, backend routes and database logic, frontend templates/scripts, unit tests, and documentation. I reviewed and tested the application, verified key workflows and budget/expense scenarios, organized the repository and screenshots, and refined the documentation to accurately reflect the implementation.

## Live Demo & Access

- **Live Application URL:** https://personal-expense-tracker-6onc.onrender.com
- **How to Access:**
  1. Open the live URL above in your browser.
  2. Click **Create an account** (or register) to create a new account, or sign in with an existing account.
  3. Once signed in, you can add, edit, search, filter, and delete expenses, set your monthly budget, view category and monthly charts, and test budget overrun warnings.
- **Hosting Notes:** Hosted on Render. If the service has been idle, the initial page load or login may take a few seconds to spin up.

## Known Limitations

* Multi-user authentication uses server-signed Flask sessions with `pbkdf2:sha256` password hashes rather than an external OAuth/SSO provider or email verification flow.
* PostgreSQL migration (`assign_unassigned_records_to_user`) is tested with SQLite in the automated test suite; live PostgreSQL execution requires a reachable `DATABASE_URL` connection string.
* Chart.js and Lucide Icons are loaded from external CDN URLs in HTML templates.
