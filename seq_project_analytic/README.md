# seq_project_analytic

Odoo module: search, group and sort journal items by project.

`analytic_distribution` is a JSON field, so Odoo can search it but cannot
group or sort by it. This adds `account.move.line.project_analytic_id` —
a stored, indexed Many2one computed from the distribution — which then
behaves like any other field in the search panel.

What you get:

- **Journal Items** — Project as a searchable field, a Group By Project
  option, a "No Project" filter, and Project as a column on the list
- Group By Project applied as the default on the Journal Items action

- **Journal Entries** — a Project search, matched through the entry's lines
- **Analytic Accounts** — *Profit and Loss* and *Download P&L* buttons on
  both the form and the list, opening or exporting the P&L restricted to
  that one project

## The P&L buttons

`account_reports.profit_and_loss` ships with **`filter_analytic = False`**,
so `_init_options_analytic` returns early and the report cannot be
restricted to a project at all.

`data/account_report_data.xml` turns it on. It lives in a data file rather
than in `post_init_hook` because **that hook runs only on install** — an
existing install updated with `-u` would never have had it applied. A data
record without `noupdate="1"` is rewritten on every upgrade, so it holds.
The uninstall hook puts it back to `False`, the value Odoo ships.

`_init_options_analytic` reads `previous_options['analytic_accounts']`, so
the Open button returns the `account_reports.action_account_report_pl`
client action with:

    action["params"] = {"options": {"analytic_accounts": self.ids},
                        "ignore_session": True}

`ignore_session` stops a filter the user left set earlier from overriding
it. Download goes through `report.export_file(options, "export_to_xlsx")`.

That same method also early-returns unless the user holds
`analytic.group_analytic_accounting`. Without it the report would silently
ignore the filter and show every project at once, so both buttons raise a
UserError instead of producing a wrong report.

The export is Odoo's **standard** P&L layout — Operating Income, Cost of
Revenue, Expenses — not the accountant's note structure of Revenue, Cost
of Sales, Personnel, Operating expenses, Finance cost. If a project P&L
ever goes to a buyer or an investor, build it to match the September
accounts rather than sending this.

Journal Entries get a search field only. One entry often spans several
projects — a bank charge accrual hits four at once — so there is no correct
Project column or Group By there: the entry would have to appear under
several groups or pick one arbitrarily. Group by project on Journal Items,
where the project actually lives.

## Editing the search view

A search view's RELAX NG schema enforces element **order**: every `<field>`
must precede the filters, separators, `<group>` and `<searchpanel>`. So
anchor each new node after a real sibling of its own kind
(`//field[@name='account_id']`, `//filter[@name='pl_accounts']`) rather than
using `position="inside"` on `//search`, which appends at the end and fails
with `RELAXNG_ERR_EXTRACONTENT: Element search has extra content: field`.

`<group>` in a search view takes **no** `string` attribute — the stock view
uses a bare `<group>`. Add group-by filters inside that existing group;
a new `<group string="...">` fails with `RELAXNG_ERR_INVALIDATTR`.

Neither error reaches the UI. Odoo reports only `Invalid view ... definition`
with `-no context-`; the real reason needs
`--log-handler odoo.tools.convert:DEBUG`.

## Installing

See the repo README for the one-time `addons_path` change. Once
`/opt/odoo19E/seq_addons` is on the path:

    sudo systemctl stop odoo
    sudo -u odoo /opt/odoo19E/.venv/bin/python3 /opt/odoo19E/odoo-bin \
        -c /etc/odoo/odoo.conf -d seq_main -i seq_project_analytic \
        --stop-after-init --no-http --logfile=
    sudo systemctl start odoo

Run `setup_analytic.py` first. The stored field computes on install, so
installing before the lines are tagged leaves it empty until the next
upgrade recomputes it.

## Two things to know

The Many2one holds **one** analytic account. Every distribution written by
`setup_analytic.py` is 100% to a single project, so it is exact today. If
anyone later splits a line 60/40 the field shows the larger share only —
fine as a filter, wrong as an amount. For split amounts use Analytic Items
(`account.analytic.line`), which is the real table behind the distribution
and carries one row per project per line.

The default Group By changes the Journal Items view for **everyone**,
including whoever is reconciling. The uninstall hook removes it again, or
delete `post_init_hook` from the manifest and upgrade to keep the filter
without the default.
