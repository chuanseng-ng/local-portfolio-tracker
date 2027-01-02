# Other Assets Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The owner keeps unlisted funds, CPF accounts and SRS in the app,
and the summary shows the whole picture: listed holdings, cash, unlisted
funds, and a separate total with CPF and SRS.

**Architecture:** A pure `domain/net_worth.py` adds up the buckets from
figures the other modules already compute. `repository/other_assets.py`
stores unlisted funds and retirement balances. One page lists both with
forms to add, update and remove. The summary and the daily snapshot use the
new totals.

**Tech Stack:** Python 3.12, Flask, sqlite3, `decimal.Decimal`, pytest,
pytest-playwright. No new dependency.

**Spec:** `docs/superpowers/specs/2027-01-01-portfolio-tracker-web-app-design.md`
section 10 ("Other assets" and "Summary" bullets) and
`docs/superpowers/specs/2027-01-01-visual-direction.md` for every screen.

## Global Constraints

- Amounts are TEXT decimals, 2 dp, ROUND_HALF_UP. Cost and value of an
  unlisted fund are 0 or more; a retirement balance is 0 or more.
- An unlisted fund has a currency, one of the currencies in the `markets`
  table (S$ by default). Its S$ figures use the latest exchange rate on
  file, the same rule and the same "rate as of" note as listed holdings. A
  fund in a currency with no rate on file is left out of every total and
  named in a warning, never counted at a rate of 1.
- CPF and SRS are always S$.
- Every unlisted fund and retirement balance has an "as of" date, set to
  today when the owner saves a new figure and editable to an earlier date;
  never in the future. A figure whose date is more than 90 days old is
  "not updated lately" and is tagged in the warning (ochre) style; it still
  counts in totals.
- The totals, in S$:
  - `invested` = listed holdings + unlisted funds + cash. This is what the
    spreadsheet calls Total, and what its history rows record.
  - `with_retirement` = `invested` + CPF accounts + SRS.
  - Unpriced listed holdings stay left out, as today.
- The summary's opening statement keeps describing listed holdings only
  ("You hold S$ …"), so its gain stays a gain on investments the owner
  trades.
- Imported rows (2 unlisted funds, 6 retirement balances in the owner's
  file) must appear and be editable without re-import.
- Every POST keeps CSRF and the one-time `submission_id`. No inline script
  or `style=`. Copy follows the visual direction's Writing rules. Money goes
  through `money()` so Hide masks it. Gains green, losses red, nothing else
  in those colours.
- Existing guarantees stay tested (360 px without sideways scroll, 44 px
  targets, labelled inputs, AA contrast both themes, no console errors,
  works without JavaScript).
- Schema changes go in migration `0008_other_assets.sql`.
- `uv run pytest -q`, `uv run ruff check .`, `uv run ruff format --check .`
  and `uv run mypy` pass before each commit.

## Review Focus

- A US$ unlisted fund: cost and value convert at the latest rate; with no
  rate it is left out and said so, on the page, the summary and the
  snapshot.
- The daily snapshot must stay continuous with imported history rows:
  `cost` and `value` are the `invested` totals, `cash` the cash balance,
  `unrealised` = value − cost.
- Two accounts with the same name (two rows called "Ordinary"): refused on
  save; imported duplicates are shown as they are.
- Removing the last fund or balance: the page and summary read correctly
  when a section is empty.
- Import wipe and the "database is empty" check still cover these tables.

---

### Task 1: Storage and totals

**Files:**
- Create: `src/setup/migrations/0008_other_assets.sql`,
  `src/repository/other_assets.py`, `src/domain/net_worth.py`
- Modify: `src/repository/imports.py` (use the new repository's inserts),
  `src/domain/snapshot.py`, `src/routes/portfolio.py` if totals are loaded
  there
- Test: `tests/repository/test_other_assets.py`,
  `tests/domain/test_net_worth.py`, `tests/domain/test_snapshot.py`

**Migration:** `ALTER TABLE manual_holdings ADD COLUMN currency TEXT NOT
NULL DEFAULT 'SGD'`; `ALTER TABLE manual_holdings ADD COLUMN remarks TEXT`.
No change to `retirement_balances`.

**Interfaces (Produces):**

```python
# repository/other_assets.py
@dataclass(frozen=True)
class UnlistedFund: id, name, currency, cost, value, remarks, as_of
@dataclass(frozen=True)
class RetirementBalance: id, account, amount, remarks, as_of
ACCOUNTS = ("Ordinary", "OA - Invest", "Special", "Medisave", "Retirement", "SRS")
def funds(conn) -> list[UnlistedFund]              # by name
def balances(conn) -> list[RetirementBalance]      # in ACCOUNTS order, others after by name
def get_fund / add_fund / update_fund / delete_fund
def get_balance / add_balance / update_balance / delete_balance

# domain/net_worth.py
@dataclass(frozen=True)
class Bucket: cost: Decimal; value: Decimal        # S$
@dataclass(frozen=True)
class NetWorth:
    listed: Bucket
    unlisted: Bucket
    cash: Decimal
    retirement: Decimal
    left_out: tuple[str, ...]      # unlisted funds with no rate
    stale: tuple[str, ...]         # names not updated in over 90 days
    @property invested_cost / invested_value / with_retirement
def net_worth(listed: Bucket, funds, balances, cash, rates, today) -> NetWorth
```

- [ ] Tests first: each total by hand; US$ fund converted; fund with no
  rate left out and named; stale at 91 days and not at 90; empty sections;
  snapshot cost, value, cash and unrealised equal the invested figures,
  with a worked example; repository round trip and ordering; duplicate
  account refused by the repository's add/update.
- [ ] Implement. Commit.

### Task 2: Other assets page and forms

**Files:**
- Create: `src/routes/other_assets_routes.py`,
  `src/routes/other_assets_form.py`, `src/templates/other_assets.html`,
  `src/templates/fund_form.html`, `src/templates/balance_form.html`
- Modify: `src/main.py`, `src/templates/_macros.html` (navigation: "Other
  assets" in the "More" menu on phone and desktop, after Cash on the
  phone), `src/static/css/app.css`
- Test: `tests/routes/test_other_assets_routes.py`,
  `tests/e2e/test_other_assets.py`

- `GET /other-assets`: opens with a sentence: "Outside the market you have
  S$ 21,000.00 in unlisted funds, and S$ 180,000.00 in CPF and SRS." (one
  half only when the other section is empty; "Nothing here yet." with both
  add links when both are). Then two sections in the ledger layout:
  - **Unlisted funds:** per fund its name, value, cost beneath in soft ink
    ("cost S$ 18,000.00"), the gain or loss with arrow and colour as
    holdings show it, "as of 30 Dec 2026", the currency when not S$ with
    the converted figure, remarks, and an "Update" link. Section total.
  - **CPF and SRS:** per account its name, amount, "as of" date, remarks,
    "Update" link. Section total. No gain figure.
  - Tags in the warning style: "not updated since 12 Jun 2026" when stale;
    "no exchange rate, left out" for a fund without a rate.
- Forms (`/other-assets/funds/new`, `/funds/<id>/edit`, `/balances/new`,
  `/balances/<id>/edit`, and a confirmed, undoable delete for each): fund
  form has name (100 characters, unique case-blind), currency, cost,
  current value, as-of date (default today), remarks (200). Balance form
  has account (a select of `ACCOUNTS` plus "Other" with a name field),
  amount, as-of date, remarks. Buttons "Save fund", "Save balance".
  Amounts accept thousands separators through the shared parser.
- Validation sentences: "Enter a name.", "A fund with this name already
  exists.", "This account already has a balance. Update it instead.",
  "Enter the amount as a number, such as 1000.50.", "Dates in the future
  are not allowed."

- [ ] Tests first: each sentence; both sections with imported-style rows;
  add, update, delete, undo for each kind; duplicates; stale and no-rate
  tags; login, CSRF, submission_id, double submit; hide-amounts; navigation;
  e2e at 360 px updating a fund's value end to end, no sideways scroll, no
  console errors.
- [ ] Implement, screenshot at 360, 768, 1280 both themes, look, fix. Commit.

### Task 3: Summary shows the whole picture

**Files:**
- Modify: `src/routes/summary_routes.py`, `src/templates/summary.html`,
  `src/static/css/app.css`, `README.md`, `docs/` where they describe the
  summary, totals or history
- Test: `tests/routes/test_summary_net_worth.py`,
  `tests/e2e/test_summary_net_worth.py`

- The summary keeps its statement and bars. The line "You also have S$ …
  in cash." is replaced by a short ledger block headed "Everything
  together", shown when there is any cash entry, unlisted fund or
  retirement balance:

  ```
  Listed holdings        S$ 120,194.37
  Unlisted funds          S$ 21,000.00
  Cash                    S$ 19,933.60
  Total                  S$ 161,127.97
  CPF and SRS            S$ 180,000.00
  Total with CPF and SRS S$ 341,127.97
  ```

  Each of the first, second, third and fifth rows links to its page. Rows
  for empty sections are omitted; the "with CPF and SRS" rows appear only
  when there is a retirement balance. Totals are in the heavier weight.
- Beneath it, in the warning style when they apply: "1 unlisted fund has
  no exchange rate and is left out." and "CPF and SRS were last updated on
  12 Jun 2026." (the oldest date among stale figures; likewise for
  unlisted funds).
- An overdrawn cash balance shows as a negative row in red and still adds
  into the totals.

- [ ] Tests first: the block by hand for several mixes including empty
  sections, overdrawn cash, a left-out fund and stale dates; links;
  hide-amounts; 360 px without sideways scroll with eight-figure amounts;
  existing summary tests updated only where the cash line legitimately
  moved.
- [ ] Implement, screenshot at 360, 768, 1280 both themes, look, fix. Commit.
