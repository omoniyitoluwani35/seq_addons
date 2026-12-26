"""Crawl the database and check it against what the workbook said.

    sudo -u odoo /opt/odoo19E/.venv/bin/python3 /opt/odoo19E/odoo-bin shell \
        -c /etc/odoo/odoo.conf -d YOUR_DB --no-http < ops/verify.py

Read-only: it writes nothing and commits nothing.

This is the check the import itself does not do. Its five blocking checks
compare the workbook against the workbook - the trial balance nets to zero,
every entry balances, GL movement equals the TB balance. All of that can
pass while the LEDGER is wrong, because nothing was comparing Odoo to the
sheet. Here the staged trial balance is read back out of the import record
and set against what is actually posted, account by account.

Every section prints OK or FAIL on its own line, and a tally at the end.
"""

from collections import defaultdict

TOL = 0.011
bar = "=" * 76
results = []


def check(label, ok, detail=""):
    results.append(ok)
    print(f"  [{'OK  ' if ok else 'FAIL'}] {label}{('  ' + detail) if detail else ''}")


print(bar)
print(f"SEQUOIA LEDGER VERIFICATION   database: {env.cr.dbname}")
print(bar)

Import = env["seq.gl.import"]
runs = Import.search([("state", "=", "done")], order="id desc")
if not runs:
    print("\nNo completed import on this database. Nothing to check against.")
else:
    run = runs[0]
    company = env.company
    print(f"Import: {run.name}   state {run.state}   "
          f"{len(runs)} completed run(s) on this database")

    # ---------------------------------------------------------- company
    print("\n1. COMPANY")
    check("currency is NGN", company.currency_id.name == "NGN",
          f"is {company.currency_id.name}")
    check("financial year ends 31/12",
          (company.fiscalyear_last_month, company.fiscalyear_last_day)
          in (("12", 31), (12, 31)))
    unaffected = env["account.account"].search(
        [("account_type", "=", "equity_unaffected")])
    check("exactly one current year earnings account", len(unaffected) == 1,
          ", ".join(f"{a.code} {a.name}" for a in unaffected) or "none")

    # ---------------------------------------------------------- accounts
    print("\n2. CHART OF ACCOUNTS")
    staged = run.account_ids
    missing, wrong_type, wrong_recon = [], [], []
    for row in staged:
        acc = env["account.account"].search([("code", "=", row.code)], limit=1)
        if not acc:
            missing.append(row.code)
            continue
        if row.account_type and acc.account_type != row.account_type:
            wrong_type.append(f"{row.code} {acc.account_type} != {row.account_type}")
        if acc.account_type in ("asset_receivable", "liability_payable") and not acc.reconcile:
            wrong_recon.append(row.code)
    check(f"all {len(staged)} workbook accounts exist in Odoo", not missing,
          ", ".join(missing[:8]))
    check("account types match what was agreed", not wrong_type,
          "; ".join(wrong_type[:5]))
    check("receivable and payable accounts are reconcilable", not wrong_recon,
          ", ".join(wrong_recon[:8]))

    # ------------------------------------------------- ledger vs the sheet
    print("\n3. LEDGER AGAINST THE TRIAL BALANCE")
    print("   (what is posted in Odoo, account by account, against what the")
    print("    workbook said that account should hold)")
    AML = env["account.move.line"]
    posted = defaultdict(float)
    for line in AML.search([("seq_gl_fingerprint", "!=", False)]):
        posted[line.account_id.code] += line.debit - line.credit
    drift = []
    for row in staged:
        have = round(posted.get(row.code, 0.0), 2)
        want = round(row.balance, 2)
        if abs(have - want) > TOL:
            drift.append((row.code, row.name, have, want))
    check(f"all {len(staged)} accounts agree with the trial balance", not drift)
    for code, name, have, want in sorted(drift, key=lambda d: -abs(d[2] - d[3]))[:12]:
        print(f"         {code:<9}{name[:34]:<36}ledger {have:>16,.2f}  "
              f"TB {want:>16,.2f}  {have - want:>+14,.2f}")
    if drift:
        print(f"         ... {len(drift)} account(s) differ in total")
    total = round(sum(posted.values()), 2)
    check("the ledger itself nets to zero", abs(total) <= TOL, f"{total:,.2f}")

    # ---------------------------------------------------------- entries
    print("\n4. ENTRIES")
    entries = run.entry_ids
    with_move = entries.filtered("move_id")
    check(f"every entry that should exist has a move",
          len(with_move) == len(entries.filtered(lambda e: e.status != "changed")),
          f"{len(with_move)} of {len(entries)}")
    unbalanced = [m for m in with_move.mapped("move_id")
                  if abs(round(sum(m.line_ids.mapped("debit"))
                               - sum(m.line_ids.mapped("credit")), 2)) > TOL]
    check("every move balances", not unbalanced,
          ", ".join(m.name for m in unbalanced[:5]))
    undated = with_move.mapped("move_id").filtered(lambda m: not m.date)
    check("every move has a date", not undated)
    sources = defaultdict(int)
    for e in entries:
        sources[e.date_source or "unset"] += 1
    inferred = sum(v for k, v in sources.items() if k != "line")
    print(f"         dates: " + ", ".join(
        f"{k} {v}" for k, v in sorted(sources.items(), key=lambda kv: -kv[1])))
    check("inferred dates are a small minority", inferred <= len(entries) * 0.35,
          f"{inferred} of {len(entries)} not from their own lines")
    conflicts = entries.filtered(lambda e: e.date_source == "conflict")
    if conflicts:
        print(f"         {len(conflicts)} entry(ies) where heading and narration "
              f"disagree - for the accountant, not a fault")

    # ------------------------------------------------------ fingerprints
    print("\n5. FINGERPRINTS")
    all_fp = [l.seq_gl_fingerprint for l in
              AML.search([("seq_gl_fingerprint", "!=", False)])]
    check("no duplicate fingerprints in the ledger",
          len(all_fp) == len(set(all_fp)),
          f"{len(all_fp)} lines, {len(set(all_fp))} distinct")
    print(f"         a re-import matches on these, so a duplicate here would")
    print(f"         make the same transaction import twice")

    # ---------------------------------------------------------- analytic
    print("\n6. PROJECT TAGGING")
    try:
        from odoo.addons.seq_gl_import.models.seq_gl_analytic import (
            in_scope, NO_ANALYTIC)
    except Exception:
        in_scope, NO_ANALYTIC = None, set()
    tagged = untagged = below = 0
    by_project = defaultdict(int)
    Analytic = env["account.analytic.account"]
    names = {str(a.id): a.name for a in Analytic.search([])}
    for line in AML.search([("seq_gl_fingerprint", "!=", False)]):
        code = line.account_id.code or ""
        if in_scope and not in_scope(code):
            continue
        if code in NO_ANALYTIC:
            below += 1
        elif line.analytic_distribution:
            tagged += 1
            for key in line.analytic_distribution:
                by_project[names.get(key, key)] += 1
        else:
            untagged += 1
    check("no in-scope line left untagged", untagged == 0, f"{untagged} untagged")
    print(f"         tagged {tagged}: " + ", ".join(
        f"{k} {v}" for k, v in sorted(by_project.items(), key=lambda kv: -kv[1])))
    print(f"         {below} left untagged below the project blocks, as intended")

    # ------------------------------------------------------------ assets
    print("\n7. ASSET REGISTER")
    assets = run.asset_ids
    made = assets.filtered("asset_id")
    live = made.mapped("asset_id").filtered(lambda a: a.state not in ("draft", "model"))
    check("assets are all still in draft", not live,
          ", ".join(live.mapped("name")[:4]) or "")
    check("every staged asset was created", len(made) == len(assets),
          f"{len(made)} of {len(assets)}")
    flagged = assets.filtered(lambda a: not a.consistent)
    print(f"         {len(assets)} assets, {len(flagged)} flagged for review, "
          f"accumulated {sum(assets.mapped('accumulated')):,.2f}")

    # ---------------------------------------------------------- journals
    print("\n8. BANK JOURNALS")
    banks = env["account.journal"].search([("type", "=", "bank")])
    no_account = banks.filtered(lambda j: not j.default_account_id)
    check(f"{len(banks)} bank journal(s), each with a default account",
          not no_account, ", ".join(no_account.mapped("code")))
    no_outstanding = []
    for j in banks:
        lines = j.inbound_payment_method_line_ids | j.outbound_payment_method_line_ids
        if lines and not any(l.payment_account_id for l in lines):
            no_outstanding.append(j.code)
    check("outstanding accounts set on each", not no_outstanding,
          ", ".join(no_outstanding))

    print(f"\n{bar}")
    bad = results.count(False)
    print(f"{len(results) - bad} of {len(results)} checks passed"
          + ("" if not bad else f"   -   {bad} FAILED, see above"))
    print(bar)
