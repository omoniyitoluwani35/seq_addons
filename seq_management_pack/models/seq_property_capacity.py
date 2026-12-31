from odoo import _, api, fields, models
from odoo.exceptions import ValidationError


class SeqPropertyCapacity(models.Model):
    """What a property could earn in a month at full occupancy.

    Occupancy is the one figure in the pack that the ledger cannot give. It
    needs to know how many rooms a property has and what a full month is
    worth, and neither is an accounting fact.

    Records are dated because capacity changes. Ali Baba did not exist before
    June 2026, and a property that adds rooms must not quietly restate last
    year's occupancy. A month with no record in force is reported as having
    no occupancy figure, not as zero occupancy: those mean different things
    and the pack prints a dash for the first.
    """

    _name = "seq.property.capacity"
    _description = "Property revenue capacity"
    _order = "analytic_account_id, date_from desc"

    analytic_account_id = fields.Many2one(
        "account.analytic.account",
        string="Property",
        required=True,
        ondelete="cascade",
        help="The project this capacity belongs to, the same one the ledger "
             "lines are tagged with.",
    )
    date_from = fields.Date(
        required=True,
        help="First day this capacity applies. For a property that opened "
             "mid-year, the month it opened.",
    )
    date_to = fields.Date(
        help="Last day this capacity applies. Leave empty while it is still "
             "the current figure.",
    )
    rooms = fields.Integer(
        required=True,
        help="Lettable rooms. Shown in the pack's capacity table.",
    )
    days_basis = fields.Integer(
        string="Days per month",
        default=28,
        required=True,
        help="The number of nights a full month is counted as. The "
             "accountant's pack has used 28.",
    )
    monthly_capacity = fields.Monetary(
        string="100% monthly capacity",
        required=True,
        currency_field="currency_id",
        help="Revenue at full occupancy for one month. Occupancy is the "
             "month's revenue over this.",
    )
    company_id = fields.Many2one(
        "res.company",
        required=True,
        default=lambda self: self.env.company,
    )
    currency_id = fields.Many2one(
        related="company_id.currency_id",
        readonly=True,
    )
    note = fields.Char(
        help="Why this figure, or what changed. Worth filling: in a year "
             "nobody remembers how a capacity was arrived at.",
    )
    active = fields.Boolean(default=True)

    @api.constrains("date_from", "date_to")
    def _check_dates(self):
        for record in self:
            if record.date_to and record.date_to < record.date_from:
                raise ValidationError(_(
                    "%s: the end date comes before the start date.",
                    record.analytic_account_id.display_name))

    @api.constrains("analytic_account_id", "date_from", "date_to")
    def _check_no_overlap(self):
        """Two capacities in force at once would make occupancy ambiguous."""
        for record in self:
            clash = self.search([
                ("id", "!=", record.id),
                ("analytic_account_id", "=", record.analytic_account_id.id),
                ("company_id", "=", record.company_id.id),
                ("date_from", "<=", record.date_to or "9999-12-31"),
                "|",
                ("date_to", "=", False),
                ("date_to", ">=", record.date_from),
            ], limit=1)
            if clash:
                raise ValidationError(_(
                    "%(property)s already has a capacity covering those "
                    "dates (%(start)s to %(end)s). Close that one off before "
                    "starting another, or occupancy has two answers.",
                    property=record.analytic_account_id.display_name,
                    start=clash.date_from,
                    end=clash.date_to or _("open")))

    @api.depends("analytic_account_id", "date_from", "date_to")
    def _compute_display_name(self):
        for record in self:
            span = (" to %s" % record.date_to if record.date_to
                    else " onwards")
            record.display_name = "%s (%s%s)" % (
                record.analytic_account_id.display_name,
                record.date_from or "?",
                span,
            )

    @api.model
    def _in_force(self, analytic_account, on_date, company=None):
        """The capacity covering on_date, or an empty recordset.

        An empty result means the property was not trading, which the pack
        prints as a dash rather than as nil occupancy.
        """
        company = company or self.env.company
        return self.search([
            ("analytic_account_id", "=", analytic_account.id),
            ("company_id", "=", company.id),
            ("date_from", "<=", on_date),
            "|",
            ("date_to", "=", False),
            ("date_to", ">=", on_date),
        ], limit=1)

    def occupancy_for(self, revenue):
        """Revenue as a share of full capacity.

        Deliberately not capped at 100%. The accountant's pack reports
        figures above it, and says why: bookings paid in one month for stays
        carried into the next. Clamping would hide that.
        """
        self.ensure_one()
        if not self.monthly_capacity:
            return None
        return revenue / self.monthly_capacity
