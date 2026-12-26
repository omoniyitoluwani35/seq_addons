{
    "name": "Sequoia GL Import",
    "version": "19.0.1.0.0",
    "summary": "Import the accountant's financial-accounts workbook: chart of accounts and journal entries",
    "description": """
Sequoia GL Import
=================

Takes the accountant's financial-accounts workbook exactly as issued and
turns it into a chart of accounts and journal entries.

The workbook's own structure is the specification:

- ``TB`` sheet: one row per account, with ACCOUNT CLASS giving the type and
  AFS (SOPL/SOFP) giving an independent second opinion on it.
- ``GL`` sheet: every row has the same six columns, and the row's *type* is
  told by which are filled. A row with a description but no account code and
  no amount is the narration, and the narration closes an entry.

Entries are never split. The workbook groups by narration, not by bank: one
entry can collect four receipts across three banks against a single sale.
An entry touching exactly one bank goes to that bank's journal; anything
else goes to the general journal, intact.

Re-importing the same workbook is expected. Each line carries a fingerprint,
so an entry already in the ledger is skipped, a new one is created, and one
that has been edited upstream is reported rather than half-duplicated.
""",
    "author": "NIVIC Tech",
    "license": "LGPL-3",
    "category": "Accounting",
    "depends": ["account", "account_asset", "analytic"],
    "data": [
        "security/ir.model.access.csv",
        "data/seq_gl_map_data.xml",
        "data/seq_gl_asset_data.xml",
        "data/seq_gl_cron.xml",
        "views/seq_gl_map_views.xml",
        "views/seq_gl_asset_views.xml",
        "views/seq_gl_import_views.xml",
    ],
    "installable": True,
    "application": False,
}
