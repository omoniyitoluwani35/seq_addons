# seq_gl_import

Imports the accountant's financial-accounts workbook as issued: the `TB`
sheet becomes the chart of accounts, the `GL` sheet becomes journal entries.

Built against `Sequoia_Financial_Accounts_Aug_-_Sept_2026.xlsx`. Measured
against that file: **96 accounts netting to 0.00, 193 entries every one of
which nets to zero, 6,992 lines with 6,992 unique fingerprints.**

## Installing

See the repo README for the one-time `addons_path` change. Once
`/opt/odoo19E/seq_addons` is on the path:

    sudo systemctl stop odoo
    sudo -u odoo /opt/odoo19E/.venv/bin/python3 /opt/odoo19E/odoo-bin \
        -c /etc/odoo/odoo.conf -d seq_main -i seq_gl_import \
        --stop-after-init --no-http --logfile=
    sudo systemctl start odoo

Then **Accounting ▸ Accounting ▸ Import Accounts Workbook**.

## Using it

1. **Read workbook** — parses both sheets into staging. Nothing is written
   to the ledger.
2. **Accounts tab** — every account is Settled, Confirm or Decide.
   *Accept the suggested types* clears the Confirm rows in one click.
   Decide rows must be touched. **The import is blocked while any remain.**
3. **Apply chart of accounts** — creates or updates `account.account`.
4. **Run checks** — five gates, all blocking. See below.
5. **Create entries** — creates the new moves in draft, skips what is
   already imported, leaves anything changed upstream alone.

On the September workbook with the seeded mappings you get **17 settled,
75 to confirm, 4 to decide**. The four are `9450`–`9453`, the payables
accounts: the workbook types them *Other Current Liability*, which is
defensible, but `liability_payable` is what lets them reconcile. That is
deliberately left to the accountant rather than seeded.

## How the workbook is read

### TB sheet

Finds the header row containing `ACCOUNT CODE`, then one row per account.
`ACCOUNT CLASS` gives the Odoo type. `AFS` (SOPL/SOFP) is an independent
second opinion, and the importer cross-checks the two — on this file they
agree on all 96, so the check fires only when something is genuinely wrong.

### GL sheet

Every row has the same six columns, and the row's *type* is told by which
are filled:

| | col 0 | col 2 | col 3 | col 4 |
|---|---|---|---|---|
| Bank line | date | code | description | signed amount |
| Counterpart | — | code | account name | signed amount |
| **Narration** | — | — | "Being expense on…" | — |

**The narration closes the entry.** A narration-shaped row with nothing
accumulated above it is a section header (`PROVIDUS BANK 2026`) and is
ignored.

Do not be tempted to split on blank rows. Blank rows are decorative here:
splitting on them merges 1,084 rows into one block that does not balance.
Splitting on the narration gives 193 entries that each net to zero.

## Journal routing

The workbook groups by **narration, not by bank** — one entry collects four
receipts across three banks against a single ₦700m sale. So entries are
never split:

| Banks touched | Entries | Goes to |
|---|---|---|
| exactly one | 152 | that bank's journal |
| two to six | 25 | the general journal, intact |
| none | 16 | the general journal |

## Re-importing

Expected, and safe. The workbook carries no transaction id — column 5 looks
like one but holds 588 distinct values across 6,164 rows — so identity is
built from content:

    sha1(date | code | amount | lowercased description) + ":" + Nth occurrence

The occurrence counter is **not optional**. 185 line-tuples repeat
legitimately across 637 rows — fourteen identical `4475 | 20.00 | bank
charges`, thirteen identical `8430 | -0.75 | vat charge` on 26 May. Without
it an incremental import drops 452 real transactions as duplicates.

Each entry then resolves to one of three outcomes:

| Lines already in the ledger | Meaning | Action |
|---|---|---|
| all | unchanged | skipped silently |
| none | new | created |
| **some** | edited upstream | **reported, never created** |

That last case is the dangerous one. Half-creating an edited entry corrupts
the ledger quietly, so the module refuses and shows you the entry instead.

## The five checks

All block. Nothing reaches the ledger unless every one passes.

1. The TB nets to zero
2. Every entry nets to zero
3. Every GL account code exists in the TB
4. **GL movement per account equals that account's TB balance, for all 96**
5. A general journal is set

Check 4 is the one that earns its keep: it is the only one that catches a
parse which silently dropped or doubled rows, and it names the account.

## Mapping tables

Both live under **Accounting ▸ Configuration ▸ GL Import Mapping** and are
data, not code.

- **Account Class Mapping** — the eleven classes this workbook uses.
  Matching is exact, including the accountant's spelling of
  `Intagible Asset`.
- **Account Overrides** — per-account decisions the class column cannot
  express: code rewrites (`6550-010` → `65501`), `3202` as a direct cost,
  and the **four** depreciation accounts. Note `4380` and `4395` are dormant
  today; they are seeded anyway so that the first posting to either lands in
  Depreciation rather than quietly in Operating Expenses.

A decision made here is remembered by account code, so the same workbook
never asks twice. Changing the type of an account that already has posted
entries moves money between statement sections.

## Still open

- **Current Year Earnings.** Odoo requires exactly one account of type
  `equity_unaffected`; the TB has none. Create it before importing, or the
  balance sheet will not present correctly.
- **Analytic.** This module does not set `analytic_distribution`. Run
  `ops/setup_analytic.py` after importing, as before.
