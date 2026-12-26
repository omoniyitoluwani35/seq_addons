"""NOTE, December 2026: the rules below now also live in the module, at
seq_gl_import/models/seq_gl_analytic.py, where tagging runs at the end of
Create entries and again nightly by cron. They were verified identical when
moved. This script stays for one-off runs and for the applicability step,
which the module does not do - but a normal monthly import no longer needs
it.


Sequoia — create the Project analytic plan and retro-tag the imported GL.

Not a standalone script: it needs Odoo's `env`, so it is fed to the shell
on stdin rather than executed.  From /opt/odoo19E/seq_addons:

    sudo -u odoo /opt/odoo19E/.venv/bin/python3 /opt/odoo19E/odoo-bin shell \
        -c /etc/odoo/odoo.conf -d YOUR_DB --no-http < ops/setup_analytic.py

Confirm those paths with `systemctl cat odoo | grep ExecStart` first, and
`-d` with the db_name in /etc/odoo/odoo.conf.  Running it with `./` gives
"Permission denied": it has no shebang and is not meant to be executed.

DRY_RUN = True first.  Read the report, settle the unallocated lines, then
flip DRY_RUN = False and run again.  Re-runnable: it only ever touches lines
that have no analytic distribution yet, so a second run is a no-op.
"""

# Reports and writes nothing unless SEQ_APPLY is set in the environment, so
# applying never means editing a tracked file on the server and then fighting
# the next git pull. To apply:
#
#   sudo -u odoo env SEQ_APPLY=1 /opt/odoo19E/.venv/bin/python3 \
#       /opt/odoo19E/odoo-bin shell -c /etc/odoo/odoo.conf -d YOUR_DB \
#       --no-http < ops/setup_analytic.py
#
import os

DRY_RUN = os.environ.get("SEQ_APPLY", "").strip().lower() not in (
    "1", "true", "yes", "y")

# Making the plan mandatory on P&L accounts stops anything new slipping
# through untagged - but imported entries arrive untagged by design and are
# tagged by this script afterwards, so turning it on mid-import blocks
# posting until this has run again. Leave it off until the import settles
# into a rhythm, then turn it on deliberately.
SET_APPLICABILITY = os.environ.get("SEQ_APPLICABILITY", "").strip().lower() in (
    "1", "true", "yes", "y")

PLAN_NAME = "Project"

# code, name  -- code shows in the analytic account list and in reports
PROJECTS = [
    ("ARU", "Arusha"),
    ("ALB", "Ali Baba"),
    ("JCB", "Jacobs Bay"),
    ("RAY", "Rayyan Garki"),
]

# Not a project. 7376 "Ikoyi Project" is 8,600,009.00 of advances toward a
# land-acquisition partnership, which the accountant reports as "Staff Loans
# and Advances / Other Current assets" in Note 15-23 and never in the P&L.
# No bank account, no journal, no inflows. Out of scope, like 7400 and 7410.
# Add it back as a project when it has its own bank account and funding.

# Reported below the project blocks, so they carry no analytic at all.
# 4370 and 4390 are Note 13 depreciation. 2011 OTHER INCOME sits at SOPL
# row 39, between "Gross Profit" and "Gross Profit Before Depreciation" -
# outside the three project blocks, the same as depreciation. Listing it
# here is what tells the difference between a deliberate gap and a rule
# that failed to match. 2010 CONSTRUCTION CONTRACT REVENUE is deliberately
# NOT listed: it is nil today, and if it ever carries a balance it should
# surface as unmatched rather than be assumed company-level.
NO_ANALYTIC = {"4370", "4390", "2011"}

# Accounts naming two projects. Tag to whoever HOLDS the balance:
# 7375/7377 are Arusha's receivables; 9550/9551 are the borrower's payables.
ACCOUNT_OVERRIDE = {
    "7375": "Arusha",       # Loan to Jacobs Bay from Arusha
    "7377": "Arusha",       # Loan to Ali Baba from Arusha
    "9550": "Jacobs Bay",   # Loan from Arusha to Jacobs Bay
    "9551": "Ali Baba",     # Loan from Arusha to Ali Baba

    # Company-level costs the accountant reports inside Note 6,
    # "Operating expenses - Arusha", so they follow him to Arusha.
    "4225": "Arusha",       # Legal, Consultancy & Professional Fees
    "4240": "Arusha",       # Printing and Office Stationery
    "4263": "Arusha",       # Other Subscriptions
}

# Longest / most specific first. "Arusha" last so the loan names above
# never win on a stray match.
# The accountant writes the same property both ways - "JACOBS BAY" on the
# revenue account, "JACOB's BAY" on the payables one - so the apostrophe is
# removed from both sides before matching. Without this, 9451 ACCOUNT
# PAYABLES JACOB's BAY falls through every rule, taking 514,640,000.00 with
# it.
APOSTROPHES = str.maketrans("", "", "'\u2018\u2019\u02bc`")


def norm(text):
    return (text or "").lower().translate(APOSTROPHES)


NAME_RULES = [
    ("ali baba",   "Ali Baba"),
    ("jacobs bay", "Jacobs Bay"),
    ("rayyan",     "Rayyan Garki"),
    ("arusha",     "Arusha"),
]

# Property-specific bank journals — catches bank charges and anything else
# posted from a dedicated account.
JOURNAL_RULES = {
    "MPARU": "Arusha",
    "MPALI": "Ali Baba",
    "SUMAB": "Ali Baba",
    "MPRAY": "Rayyan Garki",
}

# Last resort, applied only after the journal rules. Bank charges raised on
# a property's own account follow that property; charges on the four
# company-level banks have no property, and Note 6 puts them in Arusha.
ACCOUNT_FALLBACK = {
    "4475": "Arusha",       # Bank Charges
}

# Balance-sheet accounts that belong to a project. Banks, equity, tax and
# general control accounts are deliberately out of scope: the expense side of
# a payment carries the analytic, the bank side does not.
PROJECT_BS = {
    "7200", "7375", "7377", "7378",
    "9300", "9450", "9451", "9452", "9454", "9550", "9551",
}


def in_scope(code):
    return (code and code[0] in "1234") or code in PROJECT_BS


def rule_for(code, name, journal_code):
    if code in ACCOUNT_OVERRIDE:
        return ACCOUNT_OVERRIDE[code], "override"
    low = norm(name)
    for key, proj in NAME_RULES:
        if norm(key) in low:
            return proj, "account name"
    if journal_code in JOURNAL_RULES:
        return JOURNAL_RULES[journal_code], "journal"
    if code in ACCOUNT_FALLBACK:
        return ACCOUNT_FALLBACK[code], "note 6 fallback"
    return None, None


print("=" * 74)
print("SEQUOIA ANALYTIC SETUP" + ("   [DRY RUN - nothing written]" if DRY_RUN else "   [WRITING]"))
print("=" * 74)
company = env.company
print(f"Company: {company.name}   Currency: {company.currency_id.name}")

# ---------------------------------------------------------------- plan
Plan = env["account.analytic.plan"]
plan = Plan.search([("name", "=", PLAN_NAME)], limit=1)
if plan:
    print(f"\nPlan '{PLAN_NAME}' already exists (id {plan.id})")
else:
    print(f"\nPlan '{PLAN_NAME}' will be created")
    if not DRY_RUN:
        plan = Plan.create({"name": PLAN_NAME, "default_applicability": "optional"})
        print(f"  created id {plan.id}")

# ------------------------------------------------------------ accounts
AA = env["account.analytic.account"]
proj_id = {}
print("\nAnalytic accounts:")
for code, name in PROJECTS:
    acc = AA.search([("name", "=", name)], limit=1)
    if acc:
        print(f"  exists   {code}  {name}  (id {acc.id})")
        proj_id[name] = acc.id
    elif DRY_RUN:
        print(f"  CREATE   {code}  {name}")
        proj_id[name] = None
    else:
        acc = AA.create({
            "name": name,
            "code": code,
            "plan_id": plan.id,
            "company_id": company.id,
        })
        print(f"  created  {code}  {name}  (id {acc.id})")
        proj_id[name] = acc.id

# ------------------------------------------------------- applicability
# Make the plan mandatory on P&L accounts so nothing new slips through
# untagged. Best effort: the model's selection values vary by build.
print("\nApplicability (make Project mandatory on P&L accounts):")
if not SET_APPLICABILITY:
    print("  SET_APPLICABILITY is off - leaving the plan optional.")
    print("  Imported entries arrive untagged and are tagged by this script,")
    print("  so making it mandatory now would block posting a fresh import.")
elif DRY_RUN or not plan:
    print("  would add rules for account prefixes 1, 2, 3, 4")
else:
    App = env.get("account.analytic.applicability")
    if App is None:
        print("  account.analytic.applicability not present - set it in the UI instead")
    else:
        for prefix in ("1", "2", "3", "4"):
            try:
                existing = App.search([
                    ("analytic_plan_id", "=", plan.id),
                    ("account_prefix", "=", prefix),
                ], limit=1)
                if existing:
                    print(f"  prefix {prefix}: already set")
                    continue
                App.create({
                    "analytic_plan_id": plan.id,
                    "account_prefix": prefix,
                    "business_domain": "general",
                    "applicability": "mandatory",
                })
                print(f"  prefix {prefix}: mandatory")
            except Exception as e:
                print(f"  prefix {prefix}: skipped ({type(e).__name__}: {e})")
                env.cr.rollback()

# ------------------------------------------------------------- tagging
AML = env["account.move.line"]
lines = AML.search([("analytic_distribution", "=", False)])
print(f"\nJournal items with no analytic distribution: {len(lines):,}")

tagged = {}
todo = {}
below = {}
skipped_scope = 0
failed = []

for ln in lines:
    code = ln.account_id.code or ""
    if not in_scope(code):
        skipped_scope += 1
        continue
    val = ln.debit + ln.credit
    if code in NO_ANALYTIC:
        e = below.setdefault((code, ln.account_id.name), [0, 0.0])
        e[0] += 1
        e[1] += val
        continue
    proj, how = rule_for(code, ln.account_id.name, ln.journal_id.code)
    if not proj:
        key = (code, ln.account_id.name)
        e = todo.setdefault(key, [0, 0.0])
        e[0] += 1
        e[1] += val
        continue
    e = tagged.setdefault(proj, [0, 0.0, {}])
    e[0] += 1
    e[1] += val
    e[2][how] = e[2].get(how, 0) + 1
    if not DRY_RUN:
        aid = proj_id.get(proj)
        if not aid:
            continue
        try:
            ln.analytic_distribution = {str(aid): 100.0}
        except Exception as ex:
            failed.append((ln.id, ln.move_id.name, code, f"{type(ex).__name__}: {ex}"))
            env.cr.rollback()

print(f"Out of scope (banks, equity, tax, control): {skipped_scope:,}")

print("\n" + "-" * 74)
print(f"{'PROJECT':<16}{'LINES':>8}{'VALUE':>24}   MATCHED BY")
print("-" * 74)
tot_l = tot_v = 0
for proj in sorted(tagged, key=lambda p: -tagged[p][1]):
    n, v, how = tagged[proj]
    tot_l += n
    tot_v += v
    print(f"{proj:<16}{n:>8,}{v:>24,.2f}   " + ", ".join(f"{k} x{c}" for k, c in how.items()))
print("-" * 74)
print(f"{'TAGGED':<16}{tot_l:>8,}{tot_v:>24,.2f}")

if below:
    n = sum(v[0] for v in below.values())
    v = sum(v[1] for v in below.values())
    print(f"{'NO ANALYTIC':<16}{n:>8,}{v:>24,.2f}   below the project blocks (Note 13)")
    for (code, name), (n, v) in sorted(below.items(), key=lambda kv: -kv[1][1]):
        print(f"  {code:<7}{(name or '')[:46]:<48}{n:>7,}{v:>18,.2f}")

if todo:
    n = sum(v[0] for v in todo.values())
    v = sum(v[1] for v in todo.values())
    print(f"{'UNALLOCATED':<16}{n:>8,}{v:>24,.2f}")
    print("\nNo rule matched these — add one before the live run:")
    print(f"  {'CODE':<7}{'ACCOUNT':<48}{'LINES':>7}{'VALUE':>18}")
    for (code, name), (n, v) in sorted(todo.items(), key=lambda kv: -kv[1][1]):
        if v == 0:
            continue
        print(f"  {code:<7}{(name or '')[:46]:<48}{n:>7,}{v:>18,.2f}")

if failed:
    print(f"\nFAILED TO WRITE ({len(failed)}):")
    for lid, move, code, err in failed[:20]:
        print(f"  line {lid} move {move} acct {code}: {err}")
    print("  (posted entries normally still accept analytic distribution;")
    print("   if these all failed, reset the moves to draft and re-run)")

if DRY_RUN:
    print("\nDRY RUN — nothing written. Set DRY_RUN = False to apply.")
else:
    env.cr.commit()
    print("\nCommitted.")
print("=" * 74)
