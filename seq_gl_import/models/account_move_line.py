from odoo import fields, models


class AccountMoveLine(models.Model):
    _inherit = "account.move.line"

    seq_gl_fingerprint = fields.Char(
        string="GL import fingerprint",
        index=True,
        copy=False,
        help="Identity of the workbook row this line came from, so the same "
             "workbook can be re-imported without duplicating it. Content "
             "alone is not enough - the workbook legitimately repeats 185 "
             "line-tuples across 637 rows - so the fingerprint also counts "
             "which occurrence of that content this is.",
    )
