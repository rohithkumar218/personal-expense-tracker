/* FinLedger — Frontend Controller */

const CATEGORIES = ["Food", "Travel", "Shopping", "Bills", "Entertainment", "Others"];
const CATEGORY_COLORS = {
  Food: "#ea580c",
  Travel: "#0284c7",
  Shopping: "#7c3aed",
  Bills: "#0d9488",
  Entertainment: "#db2777",
  Others: "#4f46e5",
};

const state = {
  activePage: document.body.dataset.activePage || "dashboard",
  selectedMonth: getDefaultMonth(),
  pendingDeleteId: null,
  pendingDeleteTitle: "",
  charts: {
    doughnut: null,
    bar: null,
  },
};

function getDefaultMonth() {
  const saved = window.sessionStorage.getItem("finledger_month");
  if (saved && /^\d{4}-\d{2}$/.test(saved)) return saved;
  const now = new Date();
  const y = now.getFullYear();
  const m = String(now.getMonth() + 1).padStart(2, "0");
  return `${y}-${m}`;
}

function getTodayIso() {
  const now = new Date();
  const y = now.getFullYear();
  const m = String(now.getMonth() + 1).padStart(2, "0");
  const d = String(now.getDate()).padStart(2, "0");
  return `${y}-${m}-${d}`;
}

function refreshIcons() {
  if (window.lucide && typeof window.lucide.createIcons === "function") {
    window.lucide.createIcons();
  }
}

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function showToast(message, type = "success") {
  const container = document.getElementById("toastContainer");
  if (!container) return;
  const toast = document.createElement("div");
  toast.className = `toast toast-${type}`;
  toast.setAttribute("role", "status");
  toast.innerHTML = `<span>${escapeHtml(message)}</span>`;
  container.appendChild(toast);

  window.setTimeout(() => {
    toast.style.opacity = "0";
    toast.style.transform = "translateY(6px)";
    window.setTimeout(() => toast.remove(), 200);
  }, 3400);
}

/* Theme Handling */
function applyTheme(theme) {
  const normalized = theme === "dark" ? "dark" : "light";
  document.documentElement.setAttribute("data-theme", normalized);
  window.localStorage.setItem("finledger_theme", normalized);

  const moonIcon = document.getElementById("themeIconMoon");
  const sunIcon = document.getElementById("themeIconSun");
  const label = document.getElementById("themeToggleText");

  if (normalized === "dark") {
    moonIcon?.classList.add("is-hidden");
    sunIcon?.classList.remove("is-hidden");
    if (label) label.textContent = "Light Mode";
  } else {
    sunIcon?.classList.add("is-hidden");
    moonIcon?.classList.remove("is-hidden");
    if (label) label.textContent = "Dark Mode";
  }

  if (state.activePage === "dashboard") {
    loadDashboardData();
  }
}

function initTheme() {
  const saved = window.localStorage.getItem("finledger_theme") || "light";
  applyTheme(saved);
  document.getElementById("themeToggleBtn")?.addEventListener("click", () => {
    const current = document.documentElement.getAttribute("data-theme");
    applyTheme(current === "dark" ? "light" : "dark");
  });
}

/* Mobile Sidebar */
function initSidebar() {
  const sidebar = document.getElementById("sidebar");
  const backdrop = document.getElementById("sidebarBackdrop");
  const openBtn = document.getElementById("openSidebarBtn");
  const closeBtn = document.getElementById("closeSidebarBtn");

  const openMenu = () => {
    sidebar?.classList.add("is-open");
    backdrop?.classList.add("is-open");
  };
  const closeMenu = () => {
    sidebar?.classList.remove("is-open");
    backdrop?.classList.remove("is-open");
  };

  openBtn?.addEventListener("click", openMenu);
  closeBtn?.addEventListener("click", closeMenu);
  backdrop?.addEventListener("click", closeMenu);
}

function getCsrfToken() {
  const meta = document.querySelector('meta[name="csrf-token"]');
  return meta ? (meta.getAttribute("content") || "") : "";
}

/* API Helper */
async function apiRequest(url, options = {}) {
  const method = (options.method || "GET").toUpperCase();
  const headers = {
    "Content-Type": "application/json",
    ...(options.headers || {}),
  };
  if (method !== "GET" && method !== "HEAD" && method !== "OPTIONS") {
    const csrf = getCsrfToken();
    if (csrf && !headers["X-CSRF-Token"]) {
      headers["X-CSRF-Token"] = csrf;
    }
  }
  const response = await fetch(url, {
    credentials: "same-origin",
    ...options,
    headers,
  });
  if (response.status === 401 && !window.location.pathname.startsWith("/login")) {
    window.location.href = "/login";
    throw new Error("Session expired. Please log in again.");
  }
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(data.error || `Request failed with status ${response.status}`);
  }
  return data;
}
/* Expense Modal & Validation */
function showFormError(el, msg) {
  if (!el) return;
  el.textContent = msg;
  el.classList.remove("is-hidden");
}

function hideFormError(el) {
  if (!el) return;
  el.textContent = "";
  el.classList.add("is-hidden");
}

const FUTURE_DATE_ERROR_MESSAGE = "Future dates are not allowed. Please select today or a previous date.";

function syncExpenseDateMax(dateInput) {
  if (!dateInput) return;
  dateInput.max = getTodayIso();
}

function openExpenseModal(expense = null) {
  const modal = document.getElementById("expenseModal");
  const titleEl = document.getElementById("expenseModalTitle");
  const errBox = document.getElementById("expenseFormError");
  const idInput = document.getElementById("expenseIdInput");
  const nameInput = document.getElementById("expenseTitleInput");
  const amountInput = document.getElementById("expenseAmountInput");
  const catInput = document.getElementById("expenseCategoryInput");
  const dateInput = document.getElementById("expenseDateInput");
  const descInput = document.getElementById("expenseDescriptionInput");
  const btnText = document.getElementById("saveExpenseBtnText");

  hideFormError(errBox);
  syncExpenseDateMax(dateInput);

  if (expense) {
    if (titleEl) titleEl.textContent = "Edit Expense";
    if (btnText) btnText.textContent = "Update Expense";
    idInput.value = String(expense.id);
    nameInput.value = expense.title;
    amountInput.value = String(expense.amount);
    catInput.value = expense.category;
    dateInput.value = expense.expense_date;
    descInput.value = expense.description || "";
  } else {
    if (titleEl) titleEl.textContent = "Add Expense";
    if (btnText) btnText.textContent = "Save Expense";
    idInput.value = "";
    nameInput.value = "";
    amountInput.value = "";
    catInput.value = "Food";
    const todayIso = getTodayIso();
    const selectedPrefix = `${state.selectedMonth}-`;
    dateInput.value = todayIso.startsWith(selectedPrefix) ? todayIso : `${state.selectedMonth}-01`;
    if (dateInput.value > todayIso) {
      dateInput.value = todayIso;
    }
    descInput.value = "";
  }

  modal?.classList.remove("is-hidden");
  nameInput?.focus();
}

function closeExpenseModal() {
  document.getElementById("expenseModal")?.classList.add("is-hidden");
}

function validateExpensePayload(raw) {
  const title = (raw.title || "").trim();
  if (!title) {
    return { ok: false, error: "Expense title cannot be empty or contain only spaces." };
  }
  const amountNum = Number(raw.amount);
  if (!Number.isFinite(amountNum) || amountNum <= 0) {
    return { ok: false, error: "Expense amount must be greater than zero." };
  }
  if (!CATEGORIES.includes(raw.category)) {
    return { ok: false, error: "Please select a valid expense category." };
  }
  const dateStr = (raw.expense_date || "").trim();
  if (!/^\d{4}-\d{2}-\d{2}$/.test(dateStr)) {
    return { ok: false, error: "Please provide a valid expense date (YYYY-MM-DD)." };
  }
  if (dateStr > getTodayIso()) {
    return { ok: false, error: FUTURE_DATE_ERROR_MESSAGE };
  }
  return {
    ok: true,
    payload: {
      title,
      amount: raw.amount,
      category: raw.category,
      expense_date: dateStr,
      description: (raw.description || "").trim(),
    },
  };
}

function initExpenseModal() {
  const dateInput = document.getElementById("expenseDateInput");
  syncExpenseDateMax(dateInput);
  dateInput?.addEventListener("input", () => {
    syncExpenseDateMax(dateInput);
    const errBox = document.getElementById("expenseFormError");
    if (dateInput.value && dateInput.value > getTodayIso()) {
      showFormError(errBox, FUTURE_DATE_ERROR_MESSAGE);
    } else {
      hideFormError(errBox);
    }
  });
  document.getElementById("openAddModalTopBtn")?.addEventListener("click", () => openExpenseModal(null));
  document.getElementById("openAddModalSidebarBtn")?.addEventListener("click", () => openExpenseModal(null));
  document.getElementById("emptyAddExpenseBtn")?.addEventListener("click", () => openExpenseModal(null));
  document.getElementById("emptyTxAddBtn")?.addEventListener("click", () => openExpenseModal(null));

  document.getElementById("closeExpenseModalBtn")?.addEventListener("click", closeExpenseModal);
  document.getElementById("cancelExpenseModalBtn")?.addEventListener("click", closeExpenseModal);

  const form = document.getElementById("expenseForm");
  const errBox = document.getElementById("expenseFormError");
  const saveBtn = document.getElementById("saveExpenseBtn");

  form?.addEventListener("submit", async (event) => {
    event.preventDefault();
    hideFormError(errBox);

    const idVal = document.getElementById("expenseIdInput").value.trim();
    const rawData = {
      title: document.getElementById("expenseTitleInput").value,
      amount: document.getElementById("expenseAmountInput").value,
      category: document.getElementById("expenseCategoryInput").value,
      expense_date: document.getElementById("expenseDateInput").value,
      description: document.getElementById("expenseDescriptionInput").value,
    };

    const validation = validateExpensePayload(rawData);
    if (!validation.ok) {
      showFormError(errBox, validation.error);
      return;
    }

    saveBtn.disabled = true;
    try {
      if (idVal) {
        await apiRequest(`/api/expenses/${idVal}`, {
          method: "PUT",
          body: JSON.stringify(validation.payload),
        });
        showToast("Expense updated successfully.", "success");
      } else {
        await apiRequest("/api/expenses", {
          method: "POST",
          body: JSON.stringify(validation.payload),
        });
        showToast("Expense added successfully.", "success");
      }
      closeExpenseModal();
      await refreshCurrentView();
    } catch (err) {
      showFormError(errBox, err.message);
      showToast(err.message, "error");
    } finally {
      saveBtn.disabled = false;
    }
  });
}

/* Delete Confirmation Modal */
function openDeleteModal(expenseId, expenseTitle) {
  state.pendingDeleteId = expenseId;
  state.pendingDeleteTitle = expenseTitle;
  const label = document.getElementById("deleteTargetTitle");
  if (label) label.textContent = `"${expenseTitle}"`;
  document.getElementById("deleteConfirmModal")?.classList.remove("is-hidden");
}

function closeDeleteModal() {
  state.pendingDeleteId = null;
  state.pendingDeleteTitle = "";
  document.getElementById("deleteConfirmModal")?.classList.add("is-hidden");
}

function initDeleteModal() {
  document.getElementById("closeDeleteModalBtn")?.addEventListener("click", closeDeleteModal);
  document.getElementById("cancelDeleteBtn")?.addEventListener("click", closeDeleteModal);

  document.getElementById("confirmDeleteBtn")?.addEventListener("click", async () => {
    if (!state.pendingDeleteId) return;
    const confirmBtn = document.getElementById("confirmDeleteBtn");
    confirmBtn.disabled = true;
    try {
      await apiRequest(`/api/expenses/${state.pendingDeleteId}`, { method: "DELETE" });
      showToast("Expense deleted and summary updated.", "success");
      closeDeleteModal();
      await refreshCurrentView();
    } catch (err) {
      showToast(err.message, "error");
    } finally {
      confirmBtn.disabled = false;
    }
  });
}
/* Shared Summary Banner + Dashboard + Transactions + Budget Views */
function updateBudgetBanner(summary) {
  const banner = document.getElementById("budgetExceededBanner");
  const detail = document.getElementById("budgetExceededDetail");
  if (!banner || !detail) return;

  if (summary.budget_exceeded) {
    detail.textContent = `Spent ${summary.total_spent_formatted} against a ${summary.monthly_budget_formatted} budget (Remaining: ${summary.remaining_budget_formatted}).`;
    banner.classList.remove("is-hidden");
  } else {
    banner.classList.add("is-hidden");
  }
}

function renderCategoryBreakdown(summary) {
  const grid = document.getElementById("categoryBreakdownGrid");
  if (!grid) return;

  const totalSpent = Number(summary.total_spent || 0);
  grid.innerHTML = summary.category_breakdown
    .map((item) => {
      const amt = Number(item.amount || 0);
      const sharePct = totalSpent > 0 ? ((amt / totalSpent) * 100).toFixed(1) : "0.0";
      return `
      <div class="category-chip-card">
        <div class="category-chip-top">
          <span class="cat-dot" style="background-color: ${CATEGORY_COLORS[item.category] || "#4f46e5"};"></span>
          <span>${escapeHtml(item.category)}</span>
          <span class="cat-share mono-num">${sharePct}%</span>
        </div>
        <div class="category-chip-amount mono-num">${escapeHtml(item.amount_formatted)}</div>
      </div>
    `;
    })
    .join("");
}

function renderCharts(analytics) {
  if (typeof window.Chart === "undefined") return;
  const isDark = document.documentElement.getAttribute("data-theme") === "dark";
  const textColor = isDark ? "#cbd5e1" : "#475569";
  const gridColor = isDark ? "rgba(148, 163, 184, 0.14)" : "rgba(15, 23, 42, 0.08)";

  const doughnutCanvas = document.getElementById("categoryDoughnutChart");
  const doughnutEmpty = document.getElementById("doughnutEmptyState");
  const hasCategorySpend = (analytics.category_amounts || []).some((v) => Number(v) > 0);

  if (state.charts.doughnut) {
    state.charts.doughnut.destroy();
    state.charts.doughnut = null;
  }

  if (doughnutCanvas && doughnutEmpty) {
    doughnutEmpty.classList.toggle("is-hidden", hasCategorySpend);
    if (hasCategorySpend) {
      state.charts.doughnut = new window.Chart(doughnutCanvas.getContext("2d"), {
        type: "doughnut",
        data: {
          labels: analytics.categories,
          datasets: [
            {
              data: analytics.category_amounts,
              backgroundColor: analytics.categories.map((c) => CATEGORY_COLORS[c] || "#4f46e5"),
              borderWidth: 2,
              borderColor: isDark ? "#111827" : "#ffffff",
            },
          ],
        },
        options: {
          responsive: true,
          maintainAspectRatio: false,
          cutout: "62%",
          plugins: {
            legend: { position: "bottom", labels: { color: textColor, boxWidth: 12, padding: 14 } },
          },
        },
      });
    }
  }

  const barCanvas = document.getElementById("monthlyBarChart");
  const barEmpty = document.getElementById("barEmptyState");
  const monthlyLabels = analytics.monthly_labels || [];
  const monthlyAmounts = analytics.monthly_amounts || [];

  if (state.charts.bar) {
    state.charts.bar.destroy();
    state.charts.bar = null;
  }

  if (barCanvas && barEmpty) {
    barEmpty.classList.toggle("is-hidden", monthlyLabels.length > 0);
    if (monthlyLabels.length > 0) {
      state.charts.bar = new window.Chart(barCanvas.getContext("2d"), {
        type: "bar",
        data: {
          labels: monthlyLabels,
          datasets: [
            {
              label: "Monthly Spending (₹)",
              data: monthlyAmounts,
              backgroundColor: isDark ? "#14b8a6" : "#0f766e",
              borderRadius: 6,
              maxBarThickness: 44,
            },
          ],
        },
        options: {
          responsive: true,
          maintainAspectRatio: false,
          plugins: {
            legend: { display: false },
          },
          scales: {
            x: { ticks: { color: textColor }, grid: { display: false } },
            y: { ticks: { color: textColor }, grid: { color: gridColor }, beginAtZero: true },
          },
        },
      });
    }
  }
}

function buildTransactionRowHtml(tx, includeDesc = false) {
  const safeTitle = escapeHtml(tx.title);
  const safeCat = escapeHtml(tx.category);
  const safeDate = escapeHtml(tx.expense_date);
  const safeAmt = escapeHtml(tx.amount_formatted);
  const safeDesc = escapeHtml(tx.description || "—");

  return `
    <tr data-expense-id="${tx.id}">
      <td>
        <div class="tx-title">${safeTitle}</div>
        ${!includeDesc && tx.description ? `<div class="tx-desc">${escapeHtml(tx.description)}</div>` : ""}
      </td>
      <td><span class="cat-badge" data-cat="${safeCat}">${safeCat}</span></td>
      <td class="mono-num">${safeDate}</td>
      ${includeDesc ? `<td><div class="tx-desc" title="${safeDesc}">${safeDesc}</div></td>` : ""}
      <td class="text-right mono-num"><strong>${safeAmt}</strong></td>
      <td class="text-right">
        <div class="row-actions">
          <button
            class="icon-btn edit-expense-btn"
            type="button"
            title="Edit expense"
            aria-label="Edit ${safeTitle}"
            data-id="${tx.id}"
          >
            <i data-lucide="pencil"></i>
          </button>
          <button
            class="icon-btn danger delete-expense-btn"
            type="button"
            title="Delete expense"
            aria-label="Delete ${safeTitle}"
            data-id="${tx.id}"
            data-title="${safeTitle}"
          >
            <i data-lucide="trash-2"></i>
          </button>
        </div>
      </td>
    </tr>
  `;
}

function bindRowActionListeners(container, expensesList) {
  if (!container) return;
  const mapById = new Map(expensesList.map((e) => [Number(e.id), e]));

  container.querySelectorAll(".edit-expense-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const id = Number(btn.dataset.id);
      const target = mapById.get(id);
      if (target) openExpenseModal(target);
    });
  });

  container.querySelectorAll(".delete-expense-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const id = Number(btn.dataset.id);
      const title = btn.dataset.title || "this expense";
      openDeleteModal(id, title);
    });
  });
}
async function loadDashboardData() {
  const loading = document.getElementById("dashboardLoadingState");
  const empty = document.getElementById("dashboardEmptyState");
  const tableWrap = document.getElementById("dashboardTableWrap");
  const tbody = document.getElementById("recentTransactionsBody");

  loading?.classList.remove("is-hidden");
  try {
    const monthParam = encodeURIComponent(state.selectedMonth);
    const [summaryRes, analyticsRes] = await Promise.all([
      apiRequest(`/api/summary?month=${monthParam}`),
      apiRequest(`/api/analytics?month=${monthParam}`),
    ]);

    const s = summaryRes.summary;
    updateBudgetBanner(s);

    document.getElementById("kpiTotalSpent").textContent = s.total_spent_formatted;
    document.getElementById("kpiTotalCount").textContent = String(s.total_expenses);
    document.getElementById("kpiMonthlyBudget").textContent = s.has_budget
      ? s.monthly_budget_formatted
      : "Not Set";
    document.getElementById("kpiBudgetMonthMeta").textContent = `Month: ${s.budget_month}`;

    const remEl = document.getElementById("kpiRemainingBudget");
    remEl.textContent = s.has_budget ? s.remaining_budget_formatted : "—";
    remEl.classList.toggle("text-danger", Boolean(s.budget_exceeded));
    remEl.classList.toggle("text-success", Boolean(s.has_budget && !s.budget_exceeded));

    document.getElementById("kpiRemainingMeta").textContent = s.budget_exceeded
      ? "Budget limit exceeded"
      : s.has_budget
      ? `${s.utilization_pct}% of budget used`
      : "Set a budget to track remaining";

    document.getElementById("budgetUtilizationBadge").textContent = `${s.utilization_pct}%`;
    document.getElementById("budgetSpentLabel").textContent = `Spent: ${s.total_spent_formatted}`;
    document.getElementById("budgetLimitLabel").textContent = `Budget: ${s.monthly_budget_formatted}`;

    const fill = document.getElementById("budgetProgressFill");
    const track = document.getElementById("budgetProgressBarTrack");
    const clampedPct = Math.max(0, Math.min(100, s.utilization_pct));
    if (fill) {
      fill.style.width = `${clampedPct}%`;
      fill.classList.toggle("is-exceeded", Boolean(s.budget_exceeded));
      fill.classList.toggle("is-warning", !s.budget_exceeded && s.utilization_pct >= 80);
    }
    track?.setAttribute("aria-valuenow", String(clampedPct));

    document.getElementById("highestCategoryName").textContent = s.highest_category || "None yet";
    document.getElementById("highestCategoryAmount").textContent = s.highest_category_formatted;

    renderCategoryBreakdown(s);
    renderCharts(analyticsRes.analytics);

    const recent = s.recent_expenses || [];
    if (recent.length === 0) {
      empty?.classList.remove("is-hidden");
      tableWrap?.classList.add("is-hidden");
    } else {
      empty?.classList.add("is-hidden");
      tableWrap?.classList.remove("is-hidden");
      if (tbody) {
        tbody.innerHTML = recent.map((tx) => buildTransactionRowHtml(tx, false)).join("");
        bindRowActionListeners(tbody, recent);
      }
    }
    refreshIcons();
  } catch (err) {
    showToast(err.message, "error");
  } finally {
    loading?.classList.add("is-hidden");
  }
}

async function loadTransactionsData() {
  const loading = document.getElementById("transactionsLoadingState");
  const empty = document.getElementById("transactionsEmptyState");
  const tableWrap = document.getElementById("transactionsTableWrap");
  const tbody = document.getElementById("allTransactionsBody");
  const summaryEl = document.getElementById("filterResultSummary");

  const searchVal = document.getElementById("searchTitleInput")?.value || "";
  const categoryVal = document.getElementById("filterCategorySelect")?.value || "all";
  const startDateVal = document.getElementById("filterStartDateInput")?.value || "";
  const endDateVal = document.getElementById("filterEndDateInput")?.value || "";
  const sortCombined = document.getElementById("sortBySelect")?.value || "date_desc";
  const [sortBy, sortOrder] = sortCombined.split("_");

  const params = new URLSearchParams();
  if (searchVal.trim()) params.set("search", searchVal.trim());
  if (categoryVal && categoryVal !== "all") params.set("category", categoryVal);
  if (startDateVal) params.set("start_date", startDateVal);
  if (endDateVal) params.set("end_date", endDateVal);
  params.set("sort_by", sortBy || "date");
  params.set("sort_order", sortOrder || "desc");

  const exportLink = document.getElementById("exportCsvLink");
  if (exportLink) exportLink.href = `/api/expenses/export?${params.toString()}`;

  loading?.classList.remove("is-hidden");
  try {
    const [txRes, sumRes] = await Promise.all([
      apiRequest(`/api/expenses?${params.toString()}`),
      apiRequest(`/api/summary?month=${encodeURIComponent(state.selectedMonth)}`),
    ]);

    updateBudgetBanner(sumRes.summary);
    const items = txRes.expenses || [];
    if (summaryEl) {
      summaryEl.textContent = `${items.length} matching ${items.length === 1 ? "expense" : "expenses"}`;
    }

    if (items.length === 0) {
      empty?.classList.remove("is-hidden");
      tableWrap?.classList.add("is-hidden");
    } else {
      empty?.classList.add("is-hidden");
      tableWrap?.classList.remove("is-hidden");
      if (tbody) {
        tbody.innerHTML = items.map((tx) => buildTransactionRowHtml(tx, true)).join("");
        bindRowActionListeners(tbody, items);
      }
    }
    refreshIcons();
  } catch (err) {
    showToast(err.message, "error");
  } finally {
    loading?.classList.add("is-hidden");
  }
}

async function loadBudgetData() {
  const monthInput = document.getElementById("budgetMonthInput");
  const amountInput = document.getElementById("budgetAmountInput");
  if (monthInput && !monthInput.value) {
    monthInput.value = state.selectedMonth;
  }
  const activeMonth = monthInput?.value || state.selectedMonth;

  try {
    const [budgetRes, sumRes] = await Promise.all([
      apiRequest(`/api/budget?month=${encodeURIComponent(activeMonth)}`),
      apiRequest(`/api/summary?month=${encodeURIComponent(activeMonth)}`),
    ]);

    const b = budgetRes.budget;
    const s = sumRes.summary;
    updateBudgetBanner(s);

    if (amountInput && b.has_budget) {
      amountInput.value = String(b.budget);
    }

    document.getElementById("budgetStatusMonthCaption").textContent = `Calendar Month: ${activeMonth}`;
    document.getElementById("budgetPageLimitValue").textContent = s.monthly_budget_formatted;
    document.getElementById("budgetPageSpentValue").textContent = s.total_spent_formatted;

    const remEl = document.getElementById("budgetPageRemainingValue");
    remEl.textContent = s.remaining_budget_formatted;
    remEl.classList.toggle("text-danger", Boolean(s.budget_exceeded));
    remEl.classList.toggle("text-success", Boolean(s.has_budget && !s.budget_exceeded));

    const badge = document.getElementById("budgetHealthBadge");
    const warnBox = document.getElementById("budgetPageWarningBox");
    const warnText = document.getElementById("budgetPageWarningText");
    const fill = document.getElementById("budgetPageProgressFill");
    const track = document.getElementById("budgetPageProgressTrack");

    const pct = Math.max(0, Math.min(100, s.utilization_pct));
    if (fill) {
      fill.style.width = `${pct}%`;
      fill.classList.toggle("is-exceeded", Boolean(s.budget_exceeded));
      fill.classList.toggle("is-warning", !s.budget_exceeded && s.utilization_pct >= 80);
    }
    track?.setAttribute("aria-valuenow", String(pct));

    if (s.budget_exceeded) {
      badge.textContent = "Exceeded";
      badge.className = "badge badge-danger";
      warnText.textContent = `Budget exceeded by ${formatAbsRupees(Math.abs(s.remaining_budget))}. Remaining budget: ${s.remaining_budget_formatted}.`;
      warnBox?.classList.remove("is-hidden");
    } else if (s.has_budget && s.utilization_pct >= 80) {
      badge.textContent = "Near Limit";
      badge.className = "badge badge-warning";
      warnBox?.classList.add("is-hidden");
    } else {
      badge.textContent = "On Track";
      badge.className = "badge badge-success";
      warnBox?.classList.add("is-hidden");
    }
    refreshIcons();
  } catch (err) {
    showToast(err.message, "error");
  }
}

function formatAbsRupees(val) {
  const num = Number(val || 0);
  return Number.isInteger(num) ? `₹${num.toLocaleString("en-IN")}` : `₹${num.toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
}

function setInlineBudgetEditMode(editing, currentBudgetValue = "") {
  const limitSpan = document.getElementById("budgetPageLimitValue");
  const inlineInput = document.getElementById("budgetInlineAmountInput");
  const saveBtn = document.getElementById("saveInlineBudgetBtn");
  const cancelBtn = document.getElementById("cancelInlineBudgetBtn");
  const editBtn = document.getElementById("editBudgetSummaryBtn");
  const formAmountInput = document.getElementById("budgetAmountInput");

  if (!limitSpan || !inlineInput || !saveBtn || !cancelBtn) return;

  if (editing) {
    limitSpan.classList.add("is-hidden");
    inlineInput.classList.remove("is-hidden");
    saveBtn.classList.remove("is-hidden");
    cancelBtn.classList.remove("is-hidden");
    editBtn?.classList.add("is-hidden");
    const seedVal = currentBudgetValue || formAmountInput?.value || "";
    inlineInput.value = seedVal;
    inlineInput.focus();
  } else {
    limitSpan.classList.remove("is-hidden");
    inlineInput.classList.add("is-hidden");
    saveBtn.classList.add("is-hidden");
    cancelBtn.classList.add("is-hidden");
    editBtn?.classList.remove("is-hidden");
  }
}

function initBudgetPage() {
  const form = document.getElementById("budgetForm");
  const monthInput = document.getElementById("budgetMonthInput");
  const amountInput = document.getElementById("budgetAmountInput");
  const errBox = document.getElementById("budgetFormError");
  const editSummaryBtn = document.getElementById("editBudgetSummaryBtn");
  const inlineInput = document.getElementById("budgetInlineAmountInput");
  const saveInlineBtn = document.getElementById("saveInlineBudgetBtn");
  const cancelInlineBtn = document.getElementById("cancelInlineBudgetBtn");

  if (!form) return;

  editSummaryBtn?.addEventListener("click", () => {
    setInlineBudgetEditMode(true, amountInput?.value || "");
  });

  cancelInlineBtn?.addEventListener("click", () => {
    setInlineBudgetEditMode(false);
  });

  saveInlineBtn?.addEventListener("click", async () => {
    hideFormError(errBox);
    const monthVal = monthInput?.value || state.selectedMonth;
    const rawVal = inlineInput?.value ?? "";
    const budgetNum = Number(rawVal);

    if (!/^\d{4}-\d{2}$/.test(monthVal)) {
      showFormError(errBox, "Please select a valid calendar month (YYYY-MM).");
      return;
    }
    if (!Number.isFinite(budgetNum) || budgetNum <= 0) {
      showFormError(errBox, "Monthly budget must be greater than zero.");
      return;
    }

    saveInlineBtn.disabled = true;
    try {
      await apiRequest("/api/budget", {
        method: "POST",
        body: JSON.stringify({ month_year: monthVal, budget: rawVal }),
      });
      if (amountInput) amountInput.value = rawVal;
      setInlineBudgetEditMode(false);
      showToast("Monthly budget updated.", "success");
      await loadBudgetData();
    } catch (err) {
      showFormError(errBox, err.message);
      showToast(err.message, "error");
    } finally {
      saveInlineBtn.disabled = false;
    }
  });

  inlineInput?.addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      saveInlineBtn?.click();
    } else if (e.key === "Escape") {
      e.preventDefault();
      setInlineBudgetEditMode(false);
    }
  });

  form.querySelectorAll(".budget-preset-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      if (amountInput && btn.dataset.amount) {
        amountInput.value = btn.dataset.amount;
        amountInput.focus();
      }
    });
  });

  monthInput?.addEventListener("change", () => {
    if (monthInput.value) {
      state.selectedMonth = monthInput.value;
      window.sessionStorage.setItem("finledger_month", state.selectedMonth);
      const globalMonth = document.getElementById("globalMonthInput");
      if (globalMonth) globalMonth.value = state.selectedMonth;
      loadBudgetData();
    }
  });

  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    hideFormError(errBox);

    const monthVal = monthInput?.value || "";
    const budgetNum = Number(amountInput?.value);
    if (!/^\d{4}-\d{2}$/.test(monthVal)) {
      showFormError(errBox, "Please select a valid calendar month (YYYY-MM).");
      return;
    }
    if (!Number.isFinite(budgetNum) || budgetNum <= 0) {
      showFormError(errBox, "Monthly budget must be greater than zero.");
      return;
    }

    try {
      await apiRequest("/api/budget", {
        method: "POST",
        body: JSON.stringify({ month_year: monthVal, budget: amountInput.value }),
      });
      showToast("Monthly budget saved.", "success");
      await loadBudgetData();
    } catch (err) {
      showFormError(errBox, err.message);
      showToast(err.message, "error");
    }
  });
}

function initTransactionsFilters() {
  const searchInput = document.getElementById("searchTitleInput");
  const catSelect = document.getElementById("filterCategorySelect");
  const startInput = document.getElementById("filterStartDateInput");
  const endInput = document.getElementById("filterEndDateInput");
  const sortSelect = document.getElementById("sortBySelect");
  const resetBtn = document.getElementById("resetFiltersBtn");

  if (!searchInput && !catSelect) return;

  let debounceTimer = null;
  searchInput?.addEventListener("input", () => {
    window.clearTimeout(debounceTimer);
    debounceTimer = window.setTimeout(() => loadTransactionsData(), 180);
  });

  [catSelect, startInput, endInput, sortSelect].forEach((el) => {
    el?.addEventListener("change", () => loadTransactionsData());
  });

  resetBtn?.addEventListener("click", () => {
    if (searchInput) searchInput.value = "";
    if (catSelect) catSelect.value = "all";
    if (startInput) startInput.value = "";
    if (endInput) endInput.value = "";
    if (sortSelect) sortSelect.value = "date_desc";
    loadTransactionsData();
  });
}

async function refreshCurrentView() {
  if (state.activePage === "transactions") {
    await loadTransactionsData();
  } else if (state.activePage === "budget") {
    await loadBudgetData();
  } else {
    await loadDashboardData();
  }
}

function initModalsKeyboard() {
  document.addEventListener("keydown", (event) => {
    if (event.key !== "Escape") return;
    const deleteModal = document.getElementById("deleteConfirmModal");
    const expenseModal = document.getElementById("expenseModal");
    if (deleteModal && !deleteModal.classList.contains("is-hidden")) {
      closeDeleteModal();
    } else if (expenseModal && !expenseModal.classList.contains("is-hidden")) {
      closeExpenseModal();
    }
  });

  ["expenseModal", "deleteConfirmModal"].forEach((modalId) => {
    const overlay = document.getElementById(modalId);
    overlay?.addEventListener("click", (event) => {
      if (event.target === overlay) {
        if (modalId === "deleteConfirmModal") closeDeleteModal();
        else closeExpenseModal();
      }
    });
  });
}

document.addEventListener("DOMContentLoaded", () => {
  initTheme();
  initSidebar();
  initExpenseModal();
  initDeleteModal();
  initModalsKeyboard();
  initTransactionsFilters();
  initBudgetPage();

  const globalMonth = document.getElementById("globalMonthInput");
  if (globalMonth) {
    globalMonth.value = state.selectedMonth;
    globalMonth.addEventListener("change", () => {
      if (globalMonth.value) {
        state.selectedMonth = globalMonth.value;
        window.sessionStorage.setItem("finledger_month", state.selectedMonth);
        const budgetMonth = document.getElementById("budgetMonthInput");
        if (budgetMonth) budgetMonth.value = state.selectedMonth;
        refreshCurrentView();
      }
    });
  }

  refreshCurrentView();
  refreshIcons();
});
