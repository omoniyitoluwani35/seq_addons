{
    "name": "Sequoia Management Pack",
    "version": "19.0.1.0.0",
    "summary": "The monthly management accounts the accountant issues, generated from the ledger",
    "description": """
Sequoia Management Pack
=======================

Builds the monthly management accounts that were previously assembled by
hand in a spreadsheet and issued as a PDF.

Most of the pack is mechanical: the statements, the notes and the two
per-property income and expenditure summaries all come from posted entries,
grouped by the reporting headings the workbook already carries on each
account.

Two parts are not mechanical and are not pretended to be:

- Occupancy depends on how many rooms a property has and what it could earn
  at full capacity. That is reference data, not ledger data, so it is held
  in ``seq.property.capacity`` and dated, because a property that adds rooms
  must not retrospectively change last year's occupancy.
- The executive summary and the revenue commentary are written by a person.
  The pack gives them fields and keeps what they wrote with the period it
  was written about.
""",
    "author": "NIVIC Tech",
    "license": "LGPL-3",
    "category": "Accounting",
    "depends": ["account", "analytic", "seq_gl_import"],
    "data": [
        "security/ir.model.access.csv",
        "views/seq_property_capacity_views.xml",
    ],
    "installable": True,
    "application": False,
}
