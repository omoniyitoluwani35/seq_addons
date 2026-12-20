# seq_addons

Odoo 19 Enterprise addons and maintenance scripts for Sequoia Projects
Limited's accounting. Built by NIVIC Tech.

Separate from `seq_project`, which is the Airbnb Booking Sync module and
nothing else. These two concerns were briefly in one repo; they should not
be. The reservations module is on hold, the accounting work is not, and
sharing a repo meant every accounting change triggered an Airbnb module
upgrade — re-running its cron and product data files against a production
accounting database for no reason.

## What's here

| | |
|---|---|
| `seq_project_analytic/` | Search, group and sort journal items by project. Adds a stored Many2one derived from `analytic_distribution`, which is JSON and so cannot be grouped on directly. Also puts *Profit and Loss* and *Download P&L* buttons on each analytic account. |
| `seq_gl_import/` | Imports the accountant's financial-accounts workbook as issued: the `TB` sheet becomes the chart of accounts, the `GL` sheet becomes journal entries. Re-importable. |
| `ops/` | Maintenance scripts run through `odoo-bin shell`. Not modules; Odoo never imports this folder. |

Each module has its own README with the detail.

## Installing, once

The modules live here rather than in `/opt/odoo19E/custom_modules`, so this
directory goes on the addons path:

    sudo git clone https://github.com/omoniyitoluwani35/seq_addons /opt/odoo19E/seq_addons
    sudo chown -R $(stat -c '%U:%G' /opt/odoo19E/custom_modules/AirBNB) /opt/odoo19E/seq_addons
    sudo chmod -R a+rX /opt/odoo19E/seq_addons

The `stat` call copies whatever user and group the existing module runs as,
rather than assuming `odoo:odoo`.

Then in `/etc/odoo/odoo.conf`, append this directory to `addons_path`:

    addons_path = /opt/odoo19E/odoo/addons,/opt/odoo19E/custom_modules,/opt/odoo19E/seq_addons

Confirm the real config with `systemctl cat odoo | grep ExecStart` before
editing — a wrong `-c` makes Odoo fall back to its default addons path and
then blame the module (`manifest not found`) rather than the config.

## Afterwards

    cd /opt/odoo19E/seq_addons && git pull

That is the whole deployment. There is no `deploy.sh` here on purpose: these
modules carry no cron or product data, so a pull plus a targeted `-u` is
enough, and nothing else is restarted or re-run.

    sudo systemctl stop odoo
    sudo -u odoo /opt/odoo19E/.venv/bin/python3 /opt/odoo19E/odoo-bin \
        -c /etc/odoo/odoo.conf -d seq_main -u seq_project_analytic \
        --stop-after-init --no-http --logfile=
    sudo systemctl start odoo

## Migrating from the old location

`seq_project_analytic` was previously symlinked in from
`seq_project/ops/modules/`. Remove the symlink, clone here, add the addons
path, then run `-u seq_project_analytic` once so Odoo re-registers it from
the new location. Nothing is reinstalled and no data moves — Odoo finds
modules by name across the whole addons path.

    sudo rm -f /opt/odoo19E/custom_modules/seq_project_analytic

## Paths on this server

| | |
|---|---|
| python | `/opt/odoo19E/.venv/bin/python3` |
| odoo-bin | `/opt/odoo19E/odoo-bin` |
| config | `/etc/odoo/odoo.conf` |
| database | `seq_main` |
