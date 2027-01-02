# Visual direction: the passbook

Date: 2027-01-01. This replaces the "look and feel follows Finance_Track_Web"
call in section 10 of the design spec. Behaviour, routes, copy rules about
currency labels, and every accessibility requirement in that section stand.

## Subject

A private ledger for one Singapore retail investor, replacing a spreadsheet.
Two jobs: show where I stand, and record a trade in under a minute, mostly on
a phone. The vernacular is the bank passbook, the broker's contract note and
ruled ledger paper: dated lines, a margin column, ink.

## What goes

The dashboard kit: identical rounded cards with soft shadows, a big number
under a capitals label, a green accent, a doughnut chart, a floating "+"
button, capitals for labels and table headers.

## Tokens

Colour (light / dark). Name them as CSS custom properties with these names.

| Token | Light | Dark | Use |
| --- | --- | --- | --- |
| `--paper` | `#EEF3EC` | `#14201B` | page background, ledger-paper green |
| `--sheet` | `#FFFFFF` | `#1B2A24` | the surface content sits on |
| `--ink` | `#16202E` | `#E9EFE9` | text, filled buttons, the cost bar |
| `--ink-soft` | `#4A5768` | `#A9B8AE` | secondary text |
| `--rule` | `#C5D0C3` | `#2F4239` | ruled lines, the margin line |
| `--green-ink` | `#0B6B3A` | `#6FD39A` | gains, and nothing else |
| `--red-ink` | `#C22F2F` | `#FF8A80` | losses, errors |
| `--ochre` | `#8A5A00` | `#E7B95A` | warnings and price tags |

Gains are green and losses red (the owner's decision), always with the arrow
and sign so colour is never the only cue. Green means a gain and is used for
nothing else: buttons and the "Add" item stay `--ink`. Adjust a value only if a WCAG AA
contrast test fails, and then by the smallest step.

Type: one family, **Archivo** (variable, weight and width axes), served
locally. Roles:

- Statement and page headings: width 100–112, weight 600–700.
- Body and labels: width 100, weight 400–500, sentence case.
- Figures in rows and tables: width 75–88, weight 500,
  `font-variant-numeric: tabular-nums`. The narrower width is what lets a
  long amount fit on a 360 px row.
- Scale (rem): 0.8125, 0.9375, 1.0625, 1.25, 1.625, 2.25. Line height 1.45
  for text, 1.15 for the statement.
- No second typeface, no monospace, no capitals for labels or headers.

Shape: the sheet has a 4 px radius and a 1 px `--rule` border; rows inside it
have none. No shadows. Buttons: 6 px radius; primary is filled `--ink` with
`--sheet` text; secondary is a 1 px `--ink` outline.

## Layout

Everything on a sheet is left-aligned; figures right-aligned in their column.
One column on a phone. On desktop the sheet is at most 1040 px wide and sits
in the middle of the screen (the owner asked for this; it was first set
against the left). The small cards for logging in and for errors are centred
too. Narrower sheets, such as the transaction form, keep the page's left edge
so they line up with the masthead. Still not centred cards in a grid.

The ledger margin: each sheet has a narrow left column divided from the
content by a vertical `--rule` line. It carries the thing a ledger's margin
carries: the date on transaction rows, the market code on summary rows, the
type mark (Buy, Sell, Div, Split) on an instrument's history. It is
structure, not ornament; where a sheet has nothing for the margin, it has no
margin.

Summary, phone:

```
Portfolio                         Hide   ☾
──────────────────────────────────────────
You hold S$ 120,194.37.
That is S$ 13,005.84 more than it cost
you, up 12.13%.

      what you put in ▏ what it is worth
SGD │ ████████████████▏▒▒▒   S$ 40,240.00
    │                        ▲ +15.13%
USD │ ███████████████▏▒▒     S$ 39,639.60
    │                        ▲ +13.47%
UK  │ █████████████████▏▒    S$ 40,314.77
    │                        ▲ +8.07%

1 price is from 22 Dec 2026.
1 holding has no price and is left out.

Realised gain            ▲ +S$ 1,096.45
Dividends collected        S$ 10,979.46
Expected yearly dividends   S$ 3,172.02
Yield on cost                      2.96%
──────────────────────────────────────────
Summary  Holdings  [ Add ]  Transactions  More
```

### The statement

The summary opens with a sentence, not a labelled number: "You hold
S$ 120,194.37. That is S$ 13,005.84 more than it cost you, up 12.13%." For a
loss: "That is S$ 2,410.00 less than it cost you, down 3.10%." With no
holdings: "Nothing recorded yet. Add your first buy to start the ledger."
The figures are set heavier and in ink colour for gain or loss; the words
around them are normal weight. Each holdings page opens the same way in its
own currency ("Your USD holdings are worth US$ 30,492.00. …").

### The bars (the one bold element)

One horizontal bar per market on a shared scale (the longest of any cost or
value = 100%). Solid `--ink` from zero to the cost; a marker line at the
cost; then, for a gain, a `--green-ink` extension from cost to value; for a
loss, the part of the cost bar between value and cost is hatched in
`--red-ink` instead. The same bar, smaller, sits under each holding on the
holdings pages (scale shared within the page). An unpriced holding shows its
cost bar only, with the text "no price".

Build them as inline SVG with percentage `x` and `width` attributes computed
on the server as strings (no inline styles, no script needed, no floats).
Each bar has a text equivalent for screen readers ("cost S$ 34,950.31, worth
S$ 40,240.00"). A small key above the first bar names the two parts. The
bars grow from the left once when the page loads; nothing else animates on
load; none of it moves under `prefers-reduced-motion`.

The doughnut chart and its legend are removed. Chart.js stays vendored for
the later history page but is not loaded on these pages.

### Rows

Holdings, phone: name on the first line with value right; on the second,
"96 × US$ 152.00" in soft ink with the gain right; the bar beneath. Tags sit
after the price in ochre text with a 1 px ochre outline: "manual price",
"price from 22 Dec", "split-adjusted", "no price". Desktop: a ruled table
with the bar as its own column; headers in sentence case, soft ink.

Transactions: date in the margin column, then "Buy 100 Orchid Bank at
S$ 41.20", amount right-aligned (money out plain, money in with +), note
beneath in soft ink.

### Add transaction (the contract note)

A single sheet. Type picker is four equal segments; the chosen one is filled
ink. Fields per type as now. The preview is a two-line ledger entry pinned
above the button on a phone: "Now 400 units at S$ 32.5789" / "After 500
units at S$ 34.3281", plus "You pay S$ 4,132.50" or "You receive …" and, for
a sale, the realised gain in its ink colour. The button names the action:
"Save buy", "Save sale", "Save dividend", "Save split". The confirmation
uses the same word: "Buy saved." with an "Undo" button.

### Navigation

Phone: a bottom bar of five: Summary, Holdings, Add, Transactions, More.
"Add" is the filled-ink item in the middle. The floating "+" is removed.
The current page is marked by an ink bar above its label and heavier text,
not a tinted pill. Desktop: a plain top bar with the same items; "Add
transaction" is the filled button at the right, beside Hide and the theme
toggle.

## Writing

Sentence case everywhere. Plain verbs. Buttons say what happens. No "→" on
links, no middle-dot strings, no labels above content that already says what
it is. Warnings are sentences ("1 price is from 22 Dec 2026."). Empty states
say what to do next. Errors say what is wrong and how to fix it, without
apology.

## Must still hold

Every existing behaviour and test intent: 360 px with no sideways scroll,
44 px touch targets, visible focus, skip link, labelled inputs, AA contrast
in both themes, "Hide amounts" masking money (bars and percentages stay),
currency always labelled, gains and losses never by colour alone, no CDN, no
inline script or style, works without JavaScript for reading and saving.
