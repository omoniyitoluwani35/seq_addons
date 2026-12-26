"""The whole thing, end to end, on a fresh database.

Company setup, the workbook import, the bank journals, the entries, their
project tags and the asset register - in one run, in the order the
dependencies require.

    sudo -u odoo env SEQ_APPLY=1 \
        SEQ_WORKBOOK=/opt/odoo19E/workbooks/Sequoia_Oct_Nov_2026.xlsx \
        /opt/odoo19E/.venv/bin/python3 /opt/odoo19E/odoo-bin shell \
        -c /etc/odoo/odoo.conf -d YOUR_DB --no-http < ops/bootstrap.py

Without SEQ_APPLY it reports and writes nothing, as the other scripts do.
The workbook must be readable by the odoo user.

It runs setup_company.py twice on purpose. The first pass sets the currency,
the financial year and the earnings account; the eleven bank journals cannot
be created yet, because their accounts arrive with the workbook. The second
pass, after the chart is applied, creates them.

WHERE IT STOPS. An account the class map cannot place is left for a person:
the four Account Payables have a known answer and are set below, and anything
else halts the run with the account named. That is the one judgement the
import refuses to make on its own, and automating it away would be the wrong
kind of convenience.
"""

import os

DRY_RUN = os.environ.get("SEQ_APPLY", "").strip().lower() not in (
    "1", "true", "yes", "y")
WORKBOOK = os.environ.get("SEQ_WORKBOOK", "").strip()

# Decisions already taken with the accountant. The import remembers these
# itself after the first run; they are here so a fresh database does not
# stop on a question that has already been answered.
KNOWN_DECISIONS = {
    "9450": "liability_payable",
    "9451": "liability_payable",
    "9452": "liability_payable",
    "9453": "liability_payable",
}

# Run this from /opt/odoo19E/seq_addons, so the sibling script resolves.
COMPANY_SCRIPT = os.path.join("ops", "setup_company.py")
if not os.path.isfile(COMPANY_SCRIPT):
    raise SystemExit(
        f"{COMPANY_SCRIPT} not found - run this from the repo root, "
        f"not {os.getcwd()}")

bar = "=" * 74
step = 0


def heading(text):
    global step
    step += 1
    print(f"\n{bar}\nSTEP {step}: {text}\n{bar}")


print(bar)
print(f"SEQUOIA BOOTSTRAP   [{'DRY RUN - nothing written' if DRY_RUN else 'APPLYING'}]")
print(f"Database: {env.cr.dbname}   Workbook: {WORKBOOK or '(none given)'}")
print(bar)

ran = False
if not WORKBOOK or not os.path.isfile(WORKBOOK):
    print("\nSEQ_WORKBOOK must point to a readable .xlsx file. Nothing done.")
    if WORKBOOK:
        print(f"  {WORKBOOK} is not a file the odoo user can read.")
else:
    ran = True
    heading("Company: currency, financial year, earnings account")
    exec(open(COMPANY_SCRIPT).read(), globals())

    heading("Read the workbook")
    Import = env["seq.gl.import"]
    journal = env["account.journal"].search(
        [("type", "=", "general")], limit=1)
    if not journal:
        print("  no general journal on this database - cannot continue")
    else:
        print(f"  general journal: {journal.name}")
        import base64
        with open(WORKBOOK, "rb") as fh:
            payload = base64.b64encode(fh.read())
        record = Import.create({
            "name": os.path.basename(WORKBOOK),
            "file": payload,
            "filename": os.path.basename(WORKBOOK),
            "general_journal_id": journal.id,
        })
        record.action_parse()
        print(f"  parsed: {len(record.account_ids)} accounts, "
              f"{len(record.entry_ids)} entries, {len(record.asset_ids)} assets")
        print(f"  new {record.entry_new}, already imported {record.entry_existing}, "
              f"changed {record.entry_changed}")

        heading("Settle the accounts")
        record.action_accept_confirmable()
        undecided = record.account_ids.filtered(lambda a: a.state == "decide")
        blocked = undecided.filtered(lambda a: a.raw_code not in KNOWN_DECISIONS
                                     and a.code not in KNOWN_DECISIONS)
        for row in undecided - blocked:
            answer = KNOWN_DECISIONS.get(row.raw_code) or KNOWN_DECISIONS[row.code]
            print(f"  {row.raw_code:<9}{row.name[:38]:<40}-> {answer}")
            row.account_type = answer
            row.state = "settled"
        if blocked:
            print("\n  STOPPED. These accounts have no rule and no known answer:")
            for row in blocked:
                print(f"    {row.raw_code:<9}{row.name[:40]:<42}{row.reason or ''}")
            print("\n  Open the import in Odoo, set a type on each, and apply the")
            print("  chart there. The answer is remembered, so this only happens")
            print("  once per account.")
        else:
            heading("Apply the chart of accounts")
            record.action_apply_accounts()
            print(f"  state: {record.state}")

            heading("Bank journals, now that their accounts exist")
            exec(open(COMPANY_SCRIPT).read(), globals())

            heading("Run the checks")
            try:
                record.action_check()
                print("  all checks passed")
            except Exception as exc:
                print(f"  CHECK FAILED: {exc}")
                raise

            heading("Create the entries, and tag them to their projects")
            record.action_create_entries()
            print(f"  state: {record.state}")

            heading("Create the asset register")
            if record.asset_new:
                record.action_create_assets()
                print(f"  {record.asset_new} asset(s), in draft; "
                      f"{record.asset_flagged} need review")
            else:
                print("  nothing new in the register")

            print(f"\n{bar}")
            for line in (record.log or "").split("\n"):
                if line.strip():
                    print(f"  {line}")

print(f"\n{bar}")
if not ran:
    print("Nothing to commit.")
elif DRY_RUN:
    print("DRY RUN - nothing written. Re-run with SEQ_APPLY=1 to apply.")
else:
    env.cr.commit()
    print("Applied and committed.")
print(bar)
