"""Fixed asset register import.

The GL sheet already carries every depreciation entry the accountant posted.
So the assets created here must NOT re-post that history: each one is created
carrying its accumulated depreciation as already taken, which leaves Odoo to
compute only the periods still to come. Creating an asset posts nothing by
itself; the register is a register.

Why the register and not the GL purchase lines: the two agree on every total
and on no individual line. Two register rows each merge two purchases made
eighteen days apart, and the 2025 items arrive in the GL as a single undated
brought-forward figure. The register is what the trial balance agrees with,
so the register is what the assets are.
"""

from odoo import _, api, fields, models
from odoo.exceptions import UserError


class SeqGlAssetCategory(models.Model):
    """A register category and the three accounts its assets post to."""

    _name = "seq.gl.asset.category"
    _description = "GL Import: fixed asset category"
    _order = "name"

    code = fields.Char(
        required=True,
        help="The slug the parser assigns: ffe, plant, software, "
             "office_equipment.",
    )
    name = fields.Char(required=True)
    asset_code = fields.Char(
        required=True,
        help="Account holding the asset at cost, as it appears in Odoo after "
             "any code rewriting (6600, not 6600-010).",
    )
    depreciation_code = fields.Char(
        required=True,
        help="Accumulated depreciation account (66001).",
    )
    expense_code = fields.Char(
        required=True,
        help="Depreciation expense account (4390).",
    )
    rate = fields.Float(
        default=20.0,
        help="Straight line rate per year, as a percentage. The register uses "
             "20 throughout; it is held here so a change is data, not code.",
    )
    method_number = fields.Integer(
        default=60,
        help="Number of monthly periods. 60 at 20 percent a year.",
    )
    intangible = fields.Boolean(
        help="Reported under Intangible Assets rather than PPE. The statement "
             "of financial position separates computer software (Note 23), so "
             "it is flagged rather than quietly grouped with plant.",
    )
    note = fields.Char()

    _unique_code = models.Constraint(
        "UNIQUE(code)",
        "Each register category may map to only one set of accounts.",
    )


class SeqGlAssetLocation(models.Model):
    """The register's Location column, mapped to an analytic project.

    This is the only place the workbook says which property an asset belongs
    to, and it allocates the annual charge exactly: the four locations split
    the 10,459,567 of Note 13 with no remainder.
    """

    _name = "seq.gl.asset.location"
    _description = "GL Import: asset location to project"
    _order = "location"

    location = fields.Char(
        required=True,
        help="The Location text exactly as the register spells it, including "
             "variants such as Jacob Bay and Jacob's Bay.",
    )
    project_name = fields.Char(
        help="Name of the analytic account to tag. Leave empty for assets "
             "that belong to no single project, such as head office.",
    )
    note = fields.Char()

    _unique_location = models.Constraint(
        "UNIQUE(location)",
        "Each location may map to only one project.",
    )


class SeqGlImportAsset(models.Model):
    """One row of the register, staged for review before anything is created."""

    _name = "seq.gl.import.asset"
    _description = "GL Import: staged fixed asset"
    _order = "category, acquisition_date, id"

    import_id = fields.Many2one("seq.gl.import", required=True, ondelete="cascade")
    name = fields.Char(required=True)
    category = fields.Char(required=True)
    category_id = fields.Many2one("seq.gl.asset.category", readonly=True)
    location = fields.Char()
    analytic_account_id = fields.Many2one("account.analytic.account", readonly=True)

    acquisition_date = fields.Date(required=True)
    original_value = fields.Monetary(currency_field="currency_id")
    opening_accumulated = fields.Monetary(currency_field="currency_id")
    annual_charge = fields.Monetary(currency_field="currency_id")
    accumulated = fields.Monetary(
        currency_field="currency_id",
        help="Total depreciation taken to the register's cutoff. Imported as "
             "already depreciated, so Odoo posts none of it again.",
    )
    book_value = fields.Monetary(currency_field="currency_id")
    currency_id = fields.Many2one(
        "res.currency", default=lambda s: s.env.company.currency_id.id, readonly=True,
    )

    months_charged = fields.Float(
        readonly=True, digits=(5, 2),
        help="Months of charge the register's figure actually represents, at "
             "the category rate.",
    )
    months_expected = fields.Integer(
        readonly=True,
        help="Months the rule expects: month of purchase through the cutoff.",
    )
    consistent = fields.Boolean(
        readonly=True,
        help="False where the register's charge does not follow its own rule. "
             "Five of fifteen rows do not; they are hand-calculated.",
    )
    variance = fields.Monetary(
        currency_field="currency_id", compute="_compute_variance", store=True,
        help="What the inconsistency is worth. Positive means the register "
             "charged more than the rule.",
    )
    note = fields.Char()

    asset_id = fields.Many2one("account.asset", readonly=True)
    status = fields.Selection([
        ("new", "To create"),
        ("existing", "Already in Odoo"),
    ], default="new", readonly=True)

    @api.depends("original_value", "months_charged", "months_expected", "category_id.rate")
    def _compute_variance(self):
        for rec in self:
            rate = (rec.category_id.rate or 20.0) / 100.0
            per_month = rec.original_value * rate / 12.0
            rec.variance = round(
                per_month * (rec.months_charged - rec.months_expected), 2)
