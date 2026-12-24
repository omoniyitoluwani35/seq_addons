from odoo import api, fields, models


class SeqGlImportAccount(models.Model):
    """One TB row, held until the accountant has agreed where it belongs."""

    _name = "seq.gl.import.account"
    _description = "GL Import: staged account"
    _order = "state desc, code"

    import_id = fields.Many2one(
        "seq.gl.import", required=True, ondelete="cascade", index=True)

    raw_code = fields.Char("Workbook code", readonly=True)
    code = fields.Char("Odoo code", required=True)
    name = fields.Char(required=True)
    account_class = fields.Char("Account class", readonly=True)
    afs = fields.Char("AFS", readonly=True)
    balance = fields.Float("TB balance", readonly=True, digits=(16, 2))
    note_heading = fields.Char(readonly=True)
    statement_heading = fields.Char(readonly=True)

    suggested_type = fields.Char(readonly=True,
        help="What the account class alone would have given.")
    account_type = fields.Selection(
        selection=lambda self: self.env["account.account"]._fields["account_type"].selection,
        string="Type")
    reconcile = fields.Boolean()

    state = fields.Selection([
        ("settled", "Settled"),
        ("confirm", "Confirm"),
        ("decide", "Decide"),
    ], required=True, default="decide", readonly=True)
    reason = fields.Char(readonly=True,
        help="Why this account needs a decision.")

    account_id = fields.Many2one("account.account", readonly=True)
    action = fields.Selection([
        ("create", "Create"),
        ("update", "Update"),
        ("skip", "Already correct"),
    ], readonly=True)

    def action_accept(self):
        """Accept the suggestion as it stands."""
        for row in self:
            if row.account_type:
                row.state = "settled"
        return True


class SeqGlImportEntry(models.Model):
    """One narration block of the GL sheet."""

    _name = "seq.gl.import.entry"
    _description = "GL Import: staged entry"
    _order = "date, first_row"

    import_id = fields.Many2one(
        "seq.gl.import", required=True, ondelete="cascade", index=True)
    line_ids = fields.One2many("seq.gl.import.line", "entry_id")

    narration = fields.Char(required=True)
    date = fields.Date()
    section = fields.Char(
        readonly=True,
        help="The period heading in the GL that this entry is filed under.",
    )
    date_source = fields.Selection([
        ("line", "From its own lines"),
        ("section", "Period heading it is filed under"),
        ("conflict", "Heading and narration disagree"),
        ("narration", "Period named in the narration"),
        ("previous entry", "Inherited from the entry above"),
        ("opening", "Opening date"),
    ], readonly=True, help="How this entry's date was established. Anything "
                           "other than 'From its own lines' is inferred and "
                           "worth a look.")
    first_row = fields.Integer("Sheet row", readonly=True)
    last_row = fields.Integer(readonly=True)

    line_count = fields.Integer(readonly=True)
    total = fields.Float(digits=(16, 2), readonly=True,
        help="Debits less credits. Must be zero.")
    balanced = fields.Boolean(readonly=True)

    bank_codes = fields.Char(readonly=True,
        help="The bank accounts this entry touches. The workbook groups by "
             "narration, so one entry may collect receipts across several.")
    journal_id = fields.Many2one("account.journal")

    status = fields.Selection([
        ("new", "New"),
        ("existing", "Already imported"),
        ("changed", "Changed upstream"),
    ], readonly=True, default="new")
    matched_lines = fields.Integer(readonly=True,
        help="How many of this entry's lines are already in the ledger.")
    move_id = fields.Many2one("account.move", readonly=True)


class SeqGlImportLine(models.Model):
    """One amount row of the GL sheet."""

    _name = "seq.gl.import.line"
    _description = "GL Import: staged line"
    _order = "sheet_row"

    entry_id = fields.Many2one(
        "seq.gl.import.entry", required=True, ondelete="cascade", index=True)
    import_id = fields.Many2one(
        related="entry_id.import_id", store=True, index=True)

    sheet_row = fields.Integer("Row", readonly=True)
    date = fields.Date(readonly=True)
    code = fields.Char(readonly=True)
    name = fields.Char("Description", readonly=True)
    amount = fields.Float(digits=(16, 2), readonly=True,
        help="As the workbook states it: negative is a credit.")
    workbook_ref = fields.Char(readonly=True)

    fingerprint = fields.Char(readonly=True, index=True)
    account_id = fields.Many2one("account.account", readonly=True)
    already_posted = fields.Boolean(readonly=True)

    debit = fields.Float(compute="_compute_sides", digits=(16, 2))
    credit = fields.Float(compute="_compute_sides", digits=(16, 2))

    @api.depends("amount")
    def _compute_sides(self):
        for line in self:
            line.debit = line.amount if line.amount > 0 else 0.0
            line.credit = -line.amount if line.amount < 0 else 0.0
