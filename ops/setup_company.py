"""Company setup the workbook cannot supply: currency, year end, earnings
account, and a journal per bank.

Not a standalone script: it needs Odoo's `env`, so it is fed to the shell on
stdin rather than executed.  From /opt/odoo19E/seq_addons:

    sudo -u odoo /opt/odoo19E/.venv/bin/python3 /opt/odoo19E/odoo-bin shell \
        -c /etc/odoo/odoo.conf -d YOUR_DB --no-http < ops/setup_company.py

Reports and writes nothing unless SEQ_APPLY=1 is set in the environment:

    sudo -u odoo env SEQ_APPLY=1 /opt/odoo19E/.venv/bin/python3 \
        /opt/odoo19E/odoo-bin shell -c /etc/odoo/odoo.conf -d YOUR_DB \
        --no-http < ops/setup_company.py

WHY NOT SQL

Raw INSERTs would leave two of these three objects broken:

  account.account   its code is company-dependent in Odoo 17 and later, held
                    in a JSON column keyed by company rather than a plain
                    `code` field, and the account also has to be attached to
                    the company.  An INSERT that sets `code` writes a column
                    the ORM no longer reads, so the account exists and is
                    invisible.

  account.journal   creating one is not a row.  Odoo also creates its
                    sequence and a payment method line per available method;
                    without those the journal cannot register a payment, and
                    the failure surfaces much later as a missing method on a
                    payment form.

Currency and year end are plain columns and would survive SQL, but there is
no reason to use it for two fields when the other two need the ORM anyway.

Run this AFTER the chart has been applied: the bank accounts come from the
workbook, so there is nothing to attach a journal to before then.  It is
re-runnable - anything already correct is left alone.
"""

import os

DRY_RUN = os.environ.get("SEQ_APPLY", "").strip().lower() not in (
    "1", "true", "yes", "y")

CURRENCY = "NGN"
FISCAL_LAST_MONTH = "12"
FISCAL_LAST_DAY = 31

# A generic chart ships TWO equity_unaffected accounts. Odoo carries the
# year's result into that type, so two means the carry-over has a choice to
# make and the balance sheet can disagree with itself. Keep one, demote the
# other to plain equity. Set to None to leave both alone and decide by hand.
DEMOTE_EARNINGS = "999998"

# Only created when no equity_unaffected account exists at all.
EARNINGS_CODE = "5230"
EARNINGS_NAME = "CURRENT YEAR EARNINGS"

# Outstanding accounts are set once on the company; a journal with none of
# its own falls back to these, so eleven journals need no eleven pairs.
OUTSTANDING = [
    ("8900", "OUTSTANDING RECEIPTS", "asset_current"),
    ("8910", "OUTSTANDING PAYMENTS", "asset_current"),
]

# code -> (journal code, journal name).  Journal codes are capped at five
# characters and must be unique.
BANKS = {
    "8400": ("ALTC", "Alternative Current"),
    "8410": ("PROVC", "Providus Current"),
    "8420": ("MPARU", "Moniepoint - Arusha"),
    "8430": ("KUDA", "Kuda Bank"),
    "8431": ("KUDAC", "Kuda Bank - Current"),
    "8435": ("SUMM", "Summit Bank"),
    "8436": ("SUMAB", "Summit Bank - Ali Baba"),
    "8437": ("SUMJB", "Summit Bank - Jacobs Bay"),
    "8438": ("SUMAR", "Summit Bank - Arusha"),
    "8440": ("MPRAY", "Moniepoint - Rayyan"),
    "8445": ("MPALI", "Moniepoint - Ali Baba"),
}

company = env.company
Account = env["account.account"]
Journal = env["account.journal"]
bar = "=" * 74
print(bar)
print(f"SEQUOIA COMPANY SETUP   [{'DRY RUN - nothing written' if DRY_RUN else 'APPLYING'}]")
print(bar)
print(f"Company: {company.name}   Database: {env.cr.dbname}")


def account(code):
    return Account.search([("code", "=", code)], limit=1)


def ensure(code, name, account_type, reconcile=False):
    """Create an account through the ORM, so its company-dependent code lands."""
    found = account(code)
    if found:
        print(f"  have     {code}  {found.name}")
        return found
    print(f"  CREATE   {code}  {name}  ({account_type})")
    if DRY_RUN:
        return Account
    return Account.create({
        "code": code, "name": name,
        "account_type": account_type, "reconcile": reconcile,
    })


print("\n1. Currency and financial year")
ngn = env["res.currency"].with_context(active_test=False).search(
    [("name", "=", CURRENCY)], limit=1)
if not ngn:
    print(f"  {CURRENCY} not found in res.currency - nothing else can be set")
else:
    if not ngn.active:
        print(f"  activate {CURRENCY}")
        if not DRY_RUN:
            ngn.active = True
    if company.currency_id != ngn:
        print(f"  currency {company.currency_id.name} -> {CURRENCY}")
        if not DRY_RUN:
            company.currency_id = ngn
    else:
        print(f"  currency already {CURRENCY}")
    last = (company.fiscalyear_last_month, company.fiscalyear_last_day)
    if last != (FISCAL_LAST_MONTH, FISCAL_LAST_DAY):
        print(f"  year end {last[1]}/{last[0]} -> {FISCAL_LAST_DAY}/{FISCAL_LAST_MONTH}")
        if not DRY_RUN:
            company.fiscalyear_last_month = FISCAL_LAST_MONTH
            company.fiscalyear_last_day = FISCAL_LAST_DAY
    else:
        print(f"  year end already {FISCAL_LAST_DAY}/{FISCAL_LAST_MONTH}")

print("\n2. Current year earnings")
existing = Account.search([("account_type", "=", "equity_unaffected")])
if not existing:
    ensure(EARNINGS_CODE, EARNINGS_NAME, "equity_unaffected")
else:
    print(f"  have     {', '.join(f'{a.code} {a.name}' for a in existing)}")
    if len(existing) > 1:
        spare = existing.filtered(lambda a: a.code == DEMOTE_EARNINGS)
        if spare:
            print(f"  DEMOTE   {spare.code} {spare.name} -> equity, leaving "
                  f"{(existing - spare).code} as the only one")
            if not DRY_RUN:
                spare.account_type = "equity"
        else:
            print(f"  WARNING: {len(existing)} of them and DEMOTE_EARNINGS "
                  f"names none - pick one and demote the rest by hand")

print("\n3. Outstanding receipts and payments")
pair = []
for code, name, kind in OUTSTANDING:
    pair.append(ensure(code, name, kind))
# Odoo 19 has no company-level outstanding accounts: they live on each
# journal's payment method lines, so they are set per journal below.
inbound_account, outbound_account = pair[0], pair[1]
legacy = [f for f in ("account_journal_payment_debit_account_id",
                      "account_journal_payment_credit_account_id")
          if f in company._fields]
print(f"  set per journal ({'company-level fields exist too' if legacy else 'no company-level fields in this version'})")


def set_outstanding(journal):
    """Point the journal's payment methods at the outstanding accounts.

    Left empty, a payment posts straight to the bank account and never sits
    in an outstanding state, which is the step bank reconciliation matches
    against.
    """
    done = []
    for lines, acc, side in (
            (journal.inbound_payment_method_line_ids, inbound_account, "in"),
            (journal.outbound_payment_method_line_ids, outbound_account, "out")):
        for line in lines:
            if "payment_account_id" not in line._fields:
                return ["no payment_account_id on this version"]
            if not line.payment_account_id and acc:
                line.payment_account_id = acc
                done.append(f"{side}:{line.name or line.code}")
    return done

print("\n4. Bank journals")
print(f"  {'account':<9}{'journal':<8}{'name':<28}what")
made = skipped = 0
for code, (jcode, jname) in sorted(BANKS.items()):
    acc = account(code)
    if not acc:
        print(f"  {code:<9}{jcode:<8}{jname[:27]:<28}account missing - apply the chart first")
        skipped += 1
        continue
    found = Journal.search([("type", "=", "bank"), ("default_account_id", "=", acc.id)], limit=1)
    if found:
        print(f"  {code:<9}{found.code:<8}{found.name[:27]:<28}already there")
        continue
    clash = Journal.search([("code", "=", jcode)], limit=1)
    if clash:
        print(f"  {code:<9}{jcode:<8}{jname[:27]:<28}code taken by '{clash.name}' - rename one")
        skipped += 1
        continue
    print(f"  {code:<9}{jcode:<8}{jname[:27]:<28}CREATE")
    made += 1
    if not DRY_RUN:
        created = Journal.create({
            "name": jname, "code": jcode, "type": "bank",
            "default_account_id": acc.id, "company_id": company.id,
        })
        touched = set_outstanding(created)
        if touched:
            print(f"  {'':<9}{'':<8}{'':<28}outstanding set: {', '.join(touched)}")

print("\n" + "-" * 74)
# An existing journal may predate the outstanding accounts.
if not DRY_RUN:
    for j in Journal.search([("type", "=", "bank")]):
        later = set_outstanding(j)
        if later:
            print(f"  {j.code:<9}{'':<8}{'':<28}outstanding filled in: {', '.join(later)}")

print(f"{made} journal(s) to create, {skipped} skipped")
if skipped:
    print("Apply the chart of accounts in the import wizard, then run this again.")
if DRY_RUN:
    print("DRY RUN - nothing written. Re-run with SEQ_APPLY=1 to apply.")
else:
    env.cr.commit()
    print("Applied and committed.")
print(bar)
