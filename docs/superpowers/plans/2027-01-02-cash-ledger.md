# Cash Ledger Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The owner sees and keeps the cash ledger in the app: every entry
with a running total, a form to add, edit and delete entries, and entries
written automatically when a trade is recorded.

**Architecture:** A pure `domain/cash.py` computes the balance and running
totals from entries. `repository/cash_entries.py` stores them. A cash page
and form follow the transactions page. The transaction form gains two boxes
that write linked entries in the same database transaction as the trade.

**Tech Stack:** Python 3.12, Flask, sqlite3, `decimal.Decimal`, pytest,
pytest-playwright. No new dependency.

**Spec:** `docs/superpowers/specs/2027-01-01-portfolio-tracker-web-app-design.md`
section 10 (the "Cash" bullet and navigation) and
`docs/superpowers/specs/2027-01-01-visual-direction.md` for every screen.

## Global Constraints

- All cash amounts are in S$ (the base currency), stored as TEXT decimals,
  2 dp, ROUND_HALF_UP, positive. Direction comes from `flow`.
- Cash balance = sum of Inflow amounts − sum of Outflow amounts, over every
  entry. It may be negative; it is shown as it is, never clamped.
- Sub-flows: Inflow has Money Injection, Proceeds from Sale, Dividend
  Income, Interest Income, Business Income, Capital Return. Outflow has
  Money Withdrawal, Purchase of Asset. Imported rows may hold another
  pairing (the owner's sheet has one Inflow / Purchase of Asset): they are
  shown as they are, and a new or edited entry must use a listed pairing.
- Order everywhere: by date, then by id. The running total follows that
  order. Imported rows were not in date order in the sheet; the app's
  running total is by date and that is intended.
- Imported entries and entries typed directly are independent of
  transactions and never changed by them. Entries written by a trade carry
  `transaction_id` and are changed only through that trade.
- Every POST keeps CSRF and the one-time `submission_id`. No inline script
  or `style=`. Copy follows the visual direction's Writing rules. Money goes
  through the `money()` macro so Hide masks it.
- Existing guarantees stay tested (360 px without sideways scroll, 44 px
  targets, labelled inputs, AA contrast both themes, no console errors,
  works without JavaScript).
- Schema changes go in migration `0007_cash_links.sql`.
- `uv run pytest -q`, `uv run ruff check .`, `uv run ruff format --check .`
  and `uv run mypy` pass before each commit.

## Review Focus

- Editing a trade's units, price, fees, date or type must leave its linked
  cash entries agreeing with it; changing a Buy to a Split removes them.
- Deleting a trade removes its linked entries; undo restores the trade and
  the same entries, amounts and ratio included.
- A foreign trade with no exchange rate on file: the box cannot silently
  write S$ at a rate of 1.
- A sheet-imported database (321 entries, many on one date): the page stays
  quick and paged, and the running total on page 2 continues from page 1.
- Double submit of a trade must not write two cash entries.

---

### Task 1: Domain and repository

**Files:**
- Create: `src/domain/cash.py`, `src/repository/cash_entries.py`,
  `src/setup/migrations/0007_cash_links.sql`
- Modify: `src/repository/imports.py` (use the new repository's insert),
  `src/domain/snapshot.py` (cash is the balance, not 0)
- Test: `tests/domain/test_cash.py`, `tests/repository/test_cash_entries.py`,
  `tests/domain/test_snapshot.py`

**Migration:** `ALTER TABLE cash_entries ADD COLUMN link_role TEXT CHECK
(link_role IN ('trade', 'injection'))`; an index on `(date, id)`; an index
on `transaction_id`. `link_role` is NULL for independent entries.

**Interfaces (Produces):**

```python
# domain/cash.py
FLOWS: dict[str, tuple[str, ...]]          # flow -> allowed sub-flows
@dataclass(frozen=True)
class CashEntry: id, date, flow, sub_flow, amount, related_asset,
                 conversion_ratio, remarks, transaction_id, link_role
def signed(entry) -> Decimal               # +amount Inflow, −amount Outflow
def balance(entries) -> Decimal
def with_running(entries, opening=Decimal(0)) -> list[tuple[CashEntry, Decimal]]
def trade_entries(txn_type, trade_amount, ratio, paid_with_new_money, *,
                  date, asset, transaction_id) -> list[CashEntry]
# Buy  -> Outflow/Purchase of Asset (role trade); with new money, also
#         Inflow/Money Injection of the same amount (role injection)
# Sell -> Inflow/Proceeds from Sale; Div -> Inflow/Dividend Income
# Split -> []
# trade_amount is the ledger's own figure for the trade in its market
# currency (Buy cost with fees, Sell proceeds less fees, Div units × payout);
# amount = trade_amount × ratio, 2 dp.

# repository/cash_entries.py
def add(conn, entry) -> int
def get(conn, id) -> CashEntry | None
def update(conn, entry) -> None
def delete(conn, id) -> None
def page(conn, limit, offset) -> list[CashEntry]     # newest first
def count(conn) -> int
def balance(conn) -> Decimal                          # summed as Decimal
def balance_before(conn, date, id) -> Decimal         # for paged running totals
def for_transaction(conn, transaction_id) -> list[CashEntry]
def replace_for_transaction(conn, transaction_id, entries) -> None
```

- [ ] Tests first: balance and running totals incl. negative; same-date
  order by id; `trade_entries` for each type, rounding at 2 dp, new-money
  pair; repository round trip; `balance_before` agreeing with
  `with_running` across a page boundary with several entries on one date;
  sums done in Decimal, not float (amounts 0.1 and 0.2 sum to 0.30);
  snapshot cash equals the balance.
- [ ] Implement. Commit.

### Task 2: Cash page and entry form

**Files:**
- Create: `src/routes/cash_routes.py`, `src/routes/cash_form.py`,
  `src/templates/cash.html`, `src/templates/cash_form.html`
- Modify: `src/main.py`, `src/templates/_macros.html` (navigation: "Cash"
  in the desktop top bar after Transactions, and first in the "More" menu
  on the phone, whose bottom bar stays five items), `src/templates/summary.html`
  and `src/routes/summary_routes.py`, `src/static/css/app.css`
- Test: `tests/routes/test_cash_routes.py`, `tests/e2e/test_cash.py`

- `GET /cash`: opens with the sentence "You have S$ 12,345.67 in cash."
  (or "Your cash ledger is S$ 120.00 overdrawn." when negative, in red; or,
  with no entries, "No cash entries yet." and a link to add one). Then the
  ledger, newest first, 50 a page, in the ledger-with-margin layout the
  transactions page uses: date in the margin; a line such as "Money
  injection", "Purchase of asset, Orchid Bank", "Dividend income, Orchid
  Bank"; the amount signed and coloured (inflow green with +, outflow plain
  ink with −; red is kept for losses and the overdrawn sentence); the
  running total beneath in soft ink; remarks if any. Entries written by a
  trade show "from a trade" linking to that transaction's edit page and have
  no edit or delete of their own.
- `GET/POST /cash/new`, `/cash/<id>/edit`, `POST /cash/<id>/delete`: date
  (default today in the app's timezone), a direction choice "Money in" /
  "Money out", a "What for" select limited to that direction's sub-flows
  (without JavaScript it lists all as "Money in: Dividend income" and the
  server checks the pairing), amount in S$, related asset (optional, free
  text with the instrument names as suggestions), remarks (optional, 200
  characters). Save button "Save entry". Editing or deleting a linked entry
  answers 404 for POST and the page explains on GET.
- Validation sentences: "Enter an amount above 0.", "Enter a date.", "Dates
  in the future are not allowed.", "Choose what the money was for."
- Delete asks for confirmation on its own page and is undoable through the
  existing undo mechanism ("Entry deleted. Undo").
- Summary page: after the statement sentence, one more: "You also have S$
  12,345.67 in cash." linking to /cash; omitted when there are no entries.
  The holdings total is not changed by cash.

- [ ] Tests first: each sentence; paging with running totals continuous
  across pages; add, edit, delete, undo; linked entries not editable; login,
  CSRF, submission_id, double submit; pairing check without JavaScript;
  hide-amounts; navigation on phone and desktop; e2e at 360 px adding an
  entry end to end, no sideways scroll, no console errors; a page of a
  321-entry ledger renders with a bounded number of queries.
- [ ] Implement, screenshot at 360, 768, 1280 both themes, look, fix. Commit.

### Task 3: Trades write cash entries

**Files:**
- Modify: `src/routes/transaction_form.py`, `src/routes/transaction_routes.py`,
  `src/templates/transaction_form.html`, `src/static/js/txn_form.js`,
  the undo payload code for transactions
- Test: `tests/routes/test_transaction_cash.py`, `tests/e2e/test_transaction_cash.py`

- On the add and edit transaction form, for Buy, Sell and Div, a fieldset
  "Cash ledger":
  - checkbox "Also record in the cash ledger", checked by default on a new
    trade; on edit it reflects whether linked entries exist;
  - for a market that is not S$: "Exchange rate to S$" prefilled with the
    latest rate on file for that market's currency, editable, positive, up
    to 8 dp. If there is no rate on file the field is empty and required
    when the box is checked: "Enter the exchange rate, or untick the cash
    ledger box." The S$ market has no rate field and uses 1;
  - checkbox "Paid with new money", shown for Buy only, unchecked by
    default: also writes the matching Money Injection;
  - a live line (and on the server-rendered preview) "This records S$
    1,234.56 out of cash." / "into cash."
- Saving the trade and its cash entries is one database transaction, under
  the trade's submission_id. Editing a trade recomputes its linked entries
  with `replace_for_transaction` using the submitted box and rate; unticking
  removes them. Deleting removes them (already cascades). Undo of a delete
  or an edit restores the linked entries exactly as they were.
- The "before and after" confirmation shown when an old trade is edited
  also states the cash change when there is one.
- Split: the fieldset is hidden and nothing is written.

- [ ] Tests first: every Review Focus line; each type's entry and amount
  incl. fees; foreign trade with an on-file rate, an overtyped rate, and no
  rate; new-money pair; edit amount, date and type; untick on edit; delete
  and undo; double submit; without JavaScript; e2e at 360 px for a foreign
  Buy with new money.
- [ ] Implement, screenshot the form at 360 and 1280 both themes, look,
  fix. Update README and `docs/` where they describe cash or the snapshot's
  cash figure. Commit.
