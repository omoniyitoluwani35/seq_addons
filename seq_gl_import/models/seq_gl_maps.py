from odoo import fields, models


class SeqGlClassMap(models.Model):
    """The accountant's ACCOUNT CLASS -> Odoo account type.

    Data, not code: a class the accountant invents next year is a new record
    here, not a release.
    """

    _name = "seq.gl.class.map"
    _description = "GL Import: account class mapping"
    _order = "account_class"

    account_class = fields.Char(
        required=True,
        help="The value exactly as it appears in the workbook's ACCOUNT CLASS "
             "column, including any spelling the accountant uses.",
    )
    account_type = fields.Selection(
        selection=lambda self: self.env["account.account"]._fields["account_type"].selection,
        required=True,
    )
    note = fields.Char()

    _unique_class = models.Constraint(
        "UNIQUE(account_class)",
        "Each ACCOUNT CLASS may map to only one account type.",
    )


class SeqGlAccountMap(models.Model):
    """Per-account decisions that ACCOUNT CLASS cannot express.

    The workbook files 45 accounts as "Other Expense", which hides the
    difference between an operating expense, a direct cost and depreciation.
    It also carries codes Odoo will not accept. Both are settled here, once,
    and remembered.
    """

    _name = "seq.gl.account.map"
    _description = "GL Import: per-account mapping"
    _order = "code"

    code = fields.Char(
        required=True,
        help="The account code as it appears in the workbook, before any "
             "rewriting (for example 6550-010).",
    )
    code_override = fields.Char(
        help="The code to use in Odoo instead. Needed where the workbook's "
             "code contains characters Odoo rejects. Leave empty to keep the "
             "workbook's code.",
    )
    account_type = fields.Selection(
        selection=lambda self: self.env["account.account"]._fields["account_type"].selection,
        help="Overrides whatever ACCOUNT CLASS would have given. Leave empty "
             "to accept the class mapping.",
    )
    reconcile = fields.Boolean(
        help="Allow reconciliation on this account. Set it for banks, "
             "receivables and payables.",
    )
    note = fields.Char()

    _unique_code = models.Constraint(
        "UNIQUE(code)",
        "Each workbook account code may have only one mapping.",
    )
