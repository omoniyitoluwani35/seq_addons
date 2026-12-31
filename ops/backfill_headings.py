"""Copy the workbook's reporting headings onto the accounts themselves.

    sudo -u odoo /opt/odoo19E/.venv/bin/python3 /opt/odoo19E/odoo-bin shell \
        -c /etc/odoo/odoo-prod.conf -d seq_prod --no-http < ops/backfill_headings.py

Dry run by default. Set SEQ_APPLY=1 in the environment to write and commit.

Accounts imported before seq_statement_heading and seq_note_heading existed
carry neither, so the management pack has nothing to group by. The values are
still on the staging rows of the import that created those accounts, which is
where this reads them from. Later imports write the headings themselves, so
this is a one-off.

A heading already on an account is left alone: someone may have corrected it
by hand, and the workbook is not more right than they are.
"""

import os

APPLY = os.environ.get("SEQ_APPLY") == "1"
bar = "=" * 76

print(bar)
print(f"BACKFILL REPORTING HEADINGS   database: {env.cr.dbname}"
      f"   {'APPLY' if APPLY else 'DRY RUN'}")
print(bar)

Account = env["account.account"]
runs = env["seq.gl.import"].search([("state", "=", "done")], order="id desc")

if not runs:
    print("\nNo completed import on this database. Nothing to read headings from.")
elif "seq_statement_heading" not in Account._fields:
    print("\nseq_gl_import is not upgraded on this database: the heading "
          "fields do not exist yet. Upgrade the module, then run this again.")
else:
    # Newest import first, so a later workbook's heading wins over an older
    # one. Each account is settled by the first run that mentions it.
    seen = {}
    for run in runs:
        for row in run.account_ids:
            if not row.code or row.code in seen:
                continue
            if row.statement_heading or row.note_heading:
                seen[row.code] = (row.statement_heading, row.note_heading)

    print(f"\n{len(seen)} account code(s) carry a heading across "
          f"{len(runs)} completed import(s).\n")

    written = skipped = missing = 0
    changes = []
    for code, (statement, note) in sorted(seen.items()):
        account = Account.search([("code", "=", code)], limit=1)
        if not account:
            missing += 1
            continue
        vals = {}
        if statement and not account.seq_statement_heading:
            vals["seq_statement_heading"] = statement
        if note and not account.seq_note_heading:
            vals["seq_note_heading"] = note
        if not vals:
            skipped += 1
            continue
        changes.append((code, account.name, vals))
        if APPLY:
            account.write(vals)
        written += 1

    for code, name, vals in changes[:20]:
        bits = " / ".join(f"{k.replace('seq_', '').replace('_', ' ')}: {v}"
                          for k, v in vals.items())
        print(f"  {code:<10} {name[:34]:<34} {bits}")
    if len(changes) > 20:
        print(f"  ... and {len(changes) - 20} more")

    print(f"\n  to write: {written}   already set or nothing to add: {skipped}"
          f"   code not in the chart: {missing}")

    if APPLY and written:
        env.cr.commit()
        print("\nApplied and committed.")
    elif APPLY:
        print("\nNothing needed writing.")
    else:
        print("\nDry run: nothing written. Re-run with SEQ_APPLY=1 to apply.")

print(bar)
