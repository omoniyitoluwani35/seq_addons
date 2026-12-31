from odoo import fields, models


class AccountAccount(models.Model):
    """The accountant's own reporting headings, kept on the account.

    The workbook's account list carries two columns that decide where an
    account appears in the monthly management pack: which line of the
    statement it rolls into, and which note breaks it down. Until now those
    lived only on the import's staging rows, which are rebuilt every time a
    workbook is loaded, so nothing downstream could read them.

    They belong on the account, because that is what a report groups by.
    """

    _inherit = "account.account"

    seq_statement_heading = fields.Char(
        string="Statement heading",
        help="The SOFP or SPL line this account rolls into, exactly as the "
             "workbook's SFP/SPL HEADINGS column spells it. Written by the "
             "GL import; safe to correct by hand.",
    )
    seq_note_heading = fields.Char(
        string="Note heading",
        help="The note that breaks this account out, exactly as the "
             "workbook's NOTE HEADINGS column spells it. Written by the GL "
             "import; safe to correct by hand.",
    )
