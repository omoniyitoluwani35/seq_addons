import base64
import hashlib
import io
import logging

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from . import seq_gl_parser as parser
from .seq_gl_analytic import summarise

_logger = logging.getLogger(__name__)

# Odoo raises "You cannot have a receivable/payable account that is not
# reconcilable", so these two types always get it, whatever the mapping says.
RECONCILE_REQUIRED = ("asset_receivable", "liability_payable")


class SeqGlImport(models.Model):
    _name = "seq.gl.import"
    _description = "GL Import"
    _order = "create_date desc"
    _inherit = ["mail.thread"]

    name = fields.Char(required=True, default="New import", tracking=True)
    file = fields.Binary("Workbook", required=True, attachment=True)
    filename = fields.Char()
    file_hash = fields.Char(readonly=True, index=True)

    state = fields.Selection([
        ("draft", "Draft"),
        ("parsed", "Parsed"),
        ("mapped", "Accounts agreed"),
        ("checked", "Checked"),
        ("done", "Imported"),
    ], default="draft", required=True, readonly=True, tracking=True)

    account_ids = fields.One2many("seq.gl.import.account", "import_id")
    entry_ids = fields.One2many("seq.gl.import.entry", "import_id")
    line_ids = fields.One2many("seq.gl.import.line", "import_id")
    asset_ids = fields.One2many("seq.gl.import.asset", "import_id")

    decide_count = fields.Integer(compute="_compute_counts")
    entry_new = fields.Integer(compute="_compute_counts")
    entry_existing = fields.Integer(compute="_compute_counts")
    entry_changed = fields.Integer(compute="_compute_counts")
    asset_new = fields.Integer(compute="_compute_counts")
    asset_flagged = fields.Integer(compute="_compute_counts")
    log = fields.Text(readonly=True)

    opening_date = fields.Date(
        default="2025-12-31",
        required=True,
        help="Where the opening trial balance is dated, and the fallback for "
             "any entry whose date cannot be established another way.",
    )

    register_date = fields.Date(
        readonly=True,
        help="The date the fixed asset register is drawn to, read from its "
             "own heading. Every asset's depreciation is judged against it.",
    )

    general_journal_id = fields.Many2one(
        "account.journal",
        domain="[('type','=','general')]",
        help="Where entries touching more than one bank, or none, are posted. "
             "They are never split: the workbook groups by narration, and one "
             "entry can collect receipts across several banks for a single sale.",
    )

    @api.depends("account_ids.state", "entry_ids.status",
                 "asset_ids.status", "asset_ids.consistent")
    def _compute_counts(self):
        for rec in self:
            rec.decide_count = len(rec.account_ids.filtered(
                lambda a: a.state == "decide"))
            rec.entry_new = len(rec.entry_ids.filtered(
                lambda e: e.status == "new"))
            rec.entry_existing = len(rec.entry_ids.filtered(
                lambda e: e.status == "existing"))
            rec.entry_changed = len(rec.entry_ids.filtered(
                lambda e: e.status == "changed"))
            rec.asset_new = len(rec.asset_ids.filtered(
                lambda a: a.status == "new"))
            rec.asset_flagged = len(rec.asset_ids.filtered(
                lambda a: not a.consistent))

    # ------------------------------------------------------------------ parse

    def _workbook(self):
        try:
            from openpyxl import load_workbook
        except ImportError as exc:
            raise UserError(_("openpyxl is not available on this server.")) from exc
        raw = base64.b64decode(self.file or b"")
        if not raw:
            raise UserError(_("Attach the workbook first."))
        return load_workbook(io.BytesIO(raw), data_only=True, read_only=True)

    def action_parse(self):
        self.ensure_one()
        raw = base64.b64decode(self.file)
        self.file_hash = hashlib.sha256(raw).hexdigest()
        book = self._workbook()
        for sheet in ("TB", "GL"):
            if sheet not in book.sheetnames:
                raise UserError(_(
                    "The workbook has no '%s' sheet. Found: %s",
                    sheet, ", ".join(book.sheetnames)))

        self.account_ids.unlink()
        self.entry_ids.unlink()
        self.asset_ids.unlink()

        self._stage_accounts(list(parser.parse_tb(book["TB"])))
        self._stage_entries(
            parser.add_fingerprints(list(parser.parse_gl(book["GL"]))))

        # The register is optional: a workbook without it still imports.
        if "FAR" in book.sheetnames:
            self._stage_assets(list(parser.parse_far(book["FAR"])))

        self.state = "parsed"
        self._relog()
        return True

    def _stage_assets(self, rows):
        """Stage the register, resolving category and project by name.

        Neither the accounts nor the analytic accounts need exist yet: they
        are looked up again at creation, so the register can be reviewed
        before the chart is built.
        """
        Asset = self.env["seq.gl.import.asset"]
        cats = {c.code: c for c in self.env["seq.gl.asset.category"].search([])}
        places = {
            (m.location or "").strip().lower(): m
            for m in self.env["seq.gl.asset.location"].search([])
        }
        existing = {
            (a.name, a.acquisition_date, round(a.original_value, 2))
            for a in self.env["account.asset"].search(
                [("state", "!=", "model")])
        } if "account.asset" in self.env else set()

        if rows:
            self.register_date = rows[0]["cutoff"]

        for row in rows:
            cat = cats.get(row["category"])
            place = places.get((row["location"] or "").strip().lower())
            project = self.env["account.analytic.account"]
            if place and place.project_name:
                project = project.search(
                    [("name", "=", place.project_name)], limit=1)

            notes = []
            if not cat:
                notes.append(_("No accounts mapped for category '%s'.",
                               row["category"]))
            if row["location"] and not place:
                notes.append(_("Location '%s' is not mapped to a project.",
                               row["location"]))
            if place and place.project_name and not project:
                notes.append(_("Analytic account '%s' does not exist yet.",
                               place.project_name))
            if not row["cost_agrees"]:
                notes.append(_("Cost does not agree with the register's own "
                               "balance column."))
            if not row["consistent"]:
                notes.append(_(
                    "Charged %(got).2f months where the rule expects "
                    "%(want)s.", got=row["months_charged"],
                    want=row["months_expected"]))
                # Odoo resumes from the depreciation declared as already
                # taken. Where the register charged less than its own rule,
                # confirming the asset posts the shortfall as catch-up - real
                # entries the accountant has not recognised.
                if row["months_charged"] < row["months_expected"]:
                    notes.append(_(
                        "Confirming it will post catch-up depreciation for "
                        "the shortfall; leave it in draft until that is "
                        "intended."))

            key = (row["name"], row["acquisition_date"],
                   round(row["original_value"], 2))
            Asset.create({
                "import_id": self.id,
                "name": row["name"],
                "category": row["category"],
                "category_id": cat.id if cat else False,
                "location": row["location"],
                "analytic_account_id": project.id,
                "acquisition_date": row["acquisition_date"],
                "original_value": row["original_value"],
                "opening_accumulated": row["opening_accumulated"],
                "annual_charge": row["annual_charge"],
                "accumulated": row["accumulated"],
                "book_value": row["book_value"],
                "months_charged": row["months_charged"],
                "months_expected": row["months_expected"],
                "consistent": row["consistent"],
                "note": " ".join(notes)[:255],
                "status": "existing" if key in existing else "new",
            })

    def _stage_accounts(self, rows):
        classes = {
            m.account_class.strip().lower(): m
            for m in self.env["seq.gl.class.map"].search([])
        }
        overrides = {
            m.code.strip(): m
            for m in self.env["seq.gl.account.map"].search([])
        }
        Account = self.env["account.account"]
        values = []

        for row in rows:
            override = overrides.get(row["raw_code"]) or overrides.get(row["code"])
            code = (override.code_override if override and override.code_override
                    else row["code"])

            mapping = classes.get(row["account_class"].strip().lower())
            suggested = mapping.account_type if mapping else False
            chosen = (override.account_type if override and override.account_type
                      else suggested)

            reasons = []
            if not mapping:
                reasons.append(_("account class '%s' is not mapped",
                                 row["account_class"]))
            if parser.needs_code_rewrite(row["raw_code"]) and not (
                    override and override.code_override):
                reasons.append(_("code needs rewriting for Odoo"))
            if chosen and row["afs"] in ("SOPL", "SOFP"):
                is_pl = chosen in parser.PL_TYPES
                if is_pl != (row["afs"] == "SOPL"):
                    reasons.append(_(
                        "AFS says %s but the type is %s", row["afs"], chosen))
            hint = parser.name_hint(row["name"], row["afs"])
            if hint and chosen in ("expense", "liability_current", "asset_current"):
                reasons.append(_("name suggests %s", hint))

            settled_by_override = bool(override and override.account_type)
            if reasons:
                state = "decide"
            elif settled_by_override:
                state = "settled"
            else:
                state = "confirm"

            existing = Account.search([("code", "=", code)], limit=1)
            if existing:
                action = "skip" if (
                    existing.account_type == chosen
                    and existing.name == row["name"]) else "update"
            else:
                action = "create"

            values.append({
                "import_id": self.id,
                "raw_code": row["raw_code"],
                "code": code,
                "name": row["name"],
                "account_class": row["account_class"],
                "afs": row["afs"],
                "balance": row["balance"],
                "note_heading": row["note_heading"],
                "statement_heading": row["statement_heading"],
                "suggested_type": suggested or "",
                "account_type": chosen,
                "reconcile": bool(
                    (override.reconcile if override else False)
                    # Odoo refuses a receivable or payable account that
                    # cannot reconcile, so this is forced rather than asked.
                    or chosen in RECONCILE_REQUIRED
                ),
                "state": state,
                "reason": "; ".join(reasons),
                "account_id": existing.id if existing else False,
                "action": action,
            })
        self.env["seq.gl.import.account"].create(values)

    def _stage_entries(self, entries):
        posted = set(self.env["account.move.line"].search([
            ("seq_gl_fingerprint", "!=", False),
        ]).mapped("seq_gl_fingerprint"))

        # The same code rewriting the TB rows get. Without this a GL line on
        # 6550-010 resolves to 6550010 by the fallback while its TB row
        # resolved to 65501 by the override, and the two never meet.
        rewrites = {
            m.code.strip(): m.code_override.strip()
            for m in self.env["seq.gl.account.map"].search([])
            if m.code_override
        }

        # Codes the TB never mentions carry no type and can never be posted,
        # so a line on one is dropped here rather than after the entry has
        # been counted. Counting first was a quiet, permanent bug: the
        # opening trial balance lists three such accounts at zero - EXTERNAL
        # LOANS, LEASE LIABILITIES, PROV. FOR DOUBTFUL DEBTS - so its move was
        # created with 34 of 37 lines and every later import found it short
        # and called it changed, for ever. A line on an unknown code that
        # carries a balance is a real problem and still reaches the check in
        # _link_lines_to_accounts.
        known = set(self.account_ids.mapped("code")) | set(
            self.account_ids.mapped("raw_code"))

        Entry = self.env["seq.gl.import.entry"]
        previous = False
        dropped = 0
        for entry in entries:
            lines = [
                l for l in entry["lines"]
                if l["code"] in known or l["raw_code"] in known
                or abs(l["amount"]) > 0.005
            ]
            dropped += len(entry["lines"]) - len(lines)
            if not lines:
                continue
            dates = [l["date"] for l in lines if l["date"]]
            # 52 of 193 entries carry no date on any line, so it has to be
            # established. In order of how much it can be trusted.
            if dates:
                when, source = max(dates), "line"
            else:
                # The section the accountant filed it under beats the
                # narration he typed on it: the narration is copied from the
                # entry above often enough to be wrong, and the section is
                # where he physically put it. Where they disagree the section
                # is used and the entry says so, because a narration naming
                # the period an expense COVERS is not the same claim as the
                # period it was RECORDED in, and that is his call.
                here = entry.get("section_date")
                named = parser.parse_period(entry["narration"])
                if here and named and here != named:
                    when, source = here, "conflict"
                elif here:
                    when, source = here, "section"
                elif named:
                    when, source = named, "narration"
                elif "trial balance" in (entry["narration"] or "").lower():
                    when, source = self.opening_date, "opening"
                elif previous:
                    when, source = previous, "previous entry"
                else:
                    when, source = self.opening_date, "opening"
            previous = when
            banks = sorted({l["code"] for l in lines if l["code"].startswith("84")})
            matched = sum(1 for l in lines if l["fingerprint"] in posted)
            if matched == 0:
                status = "new"
            elif matched == len(lines):
                status = "existing"
            else:
                status = "changed"

            record = Entry.create({
                "import_id": self.id,
                "narration": entry["narration"] or _("(no narration)"),
                "date": when,
                "date_source": source,
                "section": entry.get("section") or "",
                "first_row": entry["first_row"],
                "last_row": entry["last_row"],
                "line_count": len(lines),
                "total": round(sum(l["amount"] for l in lines), 2),
                "balanced": abs(round(sum(l["amount"] for l in lines), 2)) < 0.005,
                "bank_codes": ", ".join(banks),
                "status": status,
                "matched_lines": matched,
            })
            self.env["seq.gl.import.line"].create([{
                "entry_id": record.id,
                "sheet_row": l["row"],
                "date": l["date"],
                "code": rewrites.get(l["raw_code"], rewrites.get(l["code"], l["code"])),
                "name": l["name"],
                "amount": l["amount"],
                "workbook_ref": l["ref"],
                "fingerprint": l["fingerprint"],
                "already_posted": l["fingerprint"] in posted,
            } for l in lines])

        if dropped:
            _logger.info(
                "seq_gl_import: dropped %s zero-value line(s) on codes absent "
                "from the TB", dropped)

    # --------------------------------------------------------------- accounts

    def action_accept_confirmable(self):
        """Accept every account that only needed confirming."""
        self.ensure_one()
        rows = self.account_ids.filtered(lambda a: a.state == "confirm")
        rows.action_accept()
        self._relog()
        return True

    def action_apply_accounts(self):
        """Create or update the chart from the agreed rows."""
        self.ensure_one()
        if self.decide_count:
            raise UserError(_(
                "%s account(s) still need a decision. Nothing is imported "
                "while any account could land in the wrong place.",
                self.decide_count))

        Account = self.env["account.account"]
        created = updated = 0
        for row in self.account_ids:
            if not row.account_type:
                raise UserError(_("Account %s has no type.", row.code))
            vals = {
                "code": row.code,
                "name": row.name,
                "account_type": row.account_type,
                "reconcile": bool(
                    row.reconcile or row.account_type in RECONCILE_REQUIRED),
                # The management pack groups by these, so they have to
                # outlive the staging rows they arrive on. A blank column in
                # the workbook does not erase a heading someone corrected by
                # hand: only a value replaces a value.
                **({"seq_statement_heading": row.statement_heading}
                   if row.statement_heading else {}),
                **({"seq_note_heading": row.note_heading}
                   if row.note_heading else {}),
            }
            account = row.account_id or Account.search(
                [("code", "=", row.code)], limit=1)
            if account:
                account.write(vals)
                updated += 1
            else:
                account = Account.create(vals)
                created += 1
            row.account_id = account

        remembered = self._remember_decisions()

        self._link_lines_to_accounts()
        self.state = "mapped"
        self._relog(_(
            "Chart applied: %(new)s created, %(upd)s updated. %(mem)s "
            "decision(s) remembered for next time.",
            new=created, upd=updated, mem=remembered))
        return True

    def _remember_decisions(self):
        """Write hand-made decisions back to the mapping table.

        A decision taken here used to live only on the import record, so the
        same accounts came back as Decide on every new workbook - the four
        Account Payables every period. A choice that merely agrees with the
        class map is not worth storing, because the class map will reach it
        again on its own. A choice that DIFFERS is the accountant overruling
        the class, and that is what has to persist.
        """
        Map = self.env["seq.gl.account.map"]
        source = _("Remembered from '%(name)s' on %(when)s.",
                   name=self.name, when=fields.Date.context_today(self))
        remembered = 0

        for row in self.account_ids:
            if not row.account_type or row.account_type == row.suggested_type:
                continue
            code = (row.raw_code or row.code).strip()
            existing = Map.search([("code", "=", code)], limit=1)
            if existing:
                # Never touch code_override: it solves a different problem
                # and may have been set by hand.
                if existing.account_type == row.account_type:
                    continue
                existing.write({
                    "account_type": row.account_type,
                    "reconcile": row.reconcile or existing.reconcile,
                    "note": source,
                })
            else:
                Map.create({
                    "code": code,
                    "account_type": row.account_type,
                    "reconcile": (
                        row.reconcile or row.account_type in RECONCILE_REQUIRED),
                    "note": source,
                })
            remembered += 1
        return remembered

    def _link_lines_to_accounts(self):
        by_code = {a.code: a.account_id for a in self.account_ids if a.account_id}
        orphan_value = {}
        orphan_lines = self.env["seq.gl.import.line"]
        for line in self.line_ids:
            account = by_code.get(line.code)
            if account:
                line.account_id = account
                continue
            orphan_value[line.code] = round(
                orphan_value.get(line.code, 0.0) + line.amount, 2)
            orphan_lines |= line

        # A code the TB never mentions is only a problem when it carries a
        # balance. The workbook's opening block lists a few accounts at zero
        # that were later dropped from the chart; they move no money and
        # removing them leaves every entry still balanced.
        real = sorted(c for c, v in orphan_value.items() if abs(v) > 0.005)
        if real:
            raise UserError(_(
                "These codes appear in the GL sheet but not in the TB sheet, "
                "so they have no type and cannot be posted: %s",
                ", ".join(real)))
        if orphan_lines:
            empty = sorted(orphan_value)
            _logger.info(
                "seq_gl_import: dropped %s zero-value line(s) on codes absent "
                "from the TB: %s", len(orphan_lines), ", ".join(empty))
            orphan_lines.unlink()

    # ---------------------------------------------------------------- checks

    def action_check(self):
        """The gate. Every check blocks."""
        self.ensure_one()
        problems = []

        tb_total = round(sum(self.account_ids.mapped("balance")), 2)
        if abs(tb_total) > 0.01:
            problems.append(_("The TB does not net to zero (%.2f).", tb_total))

        unbalanced = self.entry_ids.filtered(lambda e: not e.balanced)
        if unbalanced:
            problems.append(_(
                "%s entries do not net to zero, first at sheet row %s.",
                len(unbalanced), unbalanced[0].first_row))

        unlinked = self.line_ids.filtered(lambda l: not l.account_id)
        if unlinked:
            problems.append(_("%s GL lines have no account.", len(unlinked)))

        # The proof: movement per account must equal that account's TB balance.
        movement = {}
        for line in self.line_ids:
            movement[line.code] = round(
                movement.get(line.code, 0.0) + line.amount, 2)
        drifted = []
        for row in self.account_ids:
            if abs(round(movement.get(row.code, 0.0) - row.balance, 2)) > 0.01:
                drifted.append("%s (GL %.2f vs TB %.2f)" % (
                    row.code, movement.get(row.code, 0.0), row.balance))
        if drifted:
            problems.append(_(
                "%s account(s) where the GL movement does not equal the TB "
                "balance: %s", len(drifted), "; ".join(drifted[:8])))

        if not self.general_journal_id:
            problems.append(_("Set the general journal first."))

        if problems:
            self._relog("\n".join("FAILED: " + p for p in problems))
            raise UserError("\n\n".join(problems))

        self._assign_journals()
        self.state = "checked"
        self._relog(_("All checks passed. %s entries ready.", self.entry_new))
        return True

    def _assign_journals(self):
        """One bank -> that bank's journal. Anything else -> the general one.

        Entries are never split. The workbook groups by narration, so an entry
        touching four banks is one sale collected four ways, not four entries.
        """
        Journal = self.env["account.journal"]
        cache = {}
        for entry in self.entry_ids:
            codes = [c.strip() for c in (entry.bank_codes or "").split(",") if c.strip()]
            journal = False
            if len(codes) == 1:
                code = codes[0]
                if code not in cache:
                    cache[code] = Journal.search([
                        ("type", "=", "bank"),
                        ("default_account_id.code", "=", code),
                    ], limit=1)
                journal = cache[code]
            entry.journal_id = journal or self.general_journal_id

    # ---------------------------------------------------------------- create

    def action_create_entries(self):
        """Create the new entries, in draft. Skips what is already there."""
        self.ensure_one()
        if self.state != "checked":
            raise UserError(_("Run the checks first."))

        Move = self.env["account.move"]
        created = 0
        for entry in self.entry_ids.filtered(lambda e: e.status == "new"):
            move = Move.create({
                "move_type": "entry",
                "journal_id": entry.journal_id.id,
                "date": entry.date,
                "ref": entry.narration[:200],
                "narration": _("Imported from %s, sheet rows %s-%s",
                               self.filename or "workbook",
                               entry.first_row, entry.last_row),
                "line_ids": [(0, 0, {
                    "account_id": line.account_id.id,
                    "name": (line.name or entry.narration)[:200],
                    "debit": line.debit,
                    "credit": line.credit,
                    "seq_gl_fingerprint": line.fingerprint,
                }) for line in entry.line_ids],
            })
            entry.move_id = move
            created += 1

        self.state = "done"
        note = _(
            "Created %s entries. Skipped %s already imported. %s changed "
            "upstream and were left alone.",
            created, self.entry_existing, self.entry_changed)

        # Tag before anything can be posted. Leaving it to the nightly cron
        # would allow a posted line with no project on it, and the project
        # reports are what the client reads.
        if created:
            lines = self.env["account.move.line"].search([
                ("move_id", "in", self.entry_ids.mapped("move_id").ids),
                ("analytic_distribution", "=", False),
            ])
            if lines:
                note += "\n" + summarise(
                    self.env["account.move.line"]._seq_gl_tag_projects(lines))

        self._relog(note)
        return True

    def action_refile_entries(self):
        """Move draft entries into the journal their bank implies.

        _assign_journals runs during the checks, so an import done before the
        bank journals existed filed everything in the general journal. The
        entries are harmless where they are - nothing reconciles against them
        - but a bank's entries belong in that bank's journal, and while they
        are draft it costs nothing to put them there.

        Draft only. A posted move keeps its journal and its number; moving one
        would mean reversing and reposting, which is the accountant's call and
        not something a button should do.
        """
        self.ensure_one()
        self._assign_journals()

        moved = 0
        skipped_posted = 0
        tally = {}
        for entry in self.entry_ids:
            move = entry.move_id
            if not move or not entry.journal_id:
                continue
            if move.journal_id == entry.journal_id:
                continue
            if move.state != "draft":
                skipped_posted += 1
                continue
            # The number came from the old journal's sequence, so it is wrong
            # for the new one. Clearing it lets Odoo draw a fresh number from
            # the right sequence when the entry is posted.
            if move.name and move.name != "/":
                move.name = "/"
            move.journal_id = entry.journal_id
            tally[entry.journal_id.code] = tally.get(entry.journal_id.code, 0) + 1
            moved += 1

        note = _("Refiled %(n)s entr(ies): %(where)s.", n=moved,
                 where=", ".join(f"{k} {v}" for k, v in sorted(tally.items()))
                 or _("nothing to move"))
        if skipped_posted:
            note += _(" %(p)s already posted and left where they are.",
                      p=skipped_posted)
        self._relog(note)
        return True

    # ---------------------------------------------------------------- assets

    # The field that declares prior depreciation has been spelled both ways
    # across versions, so it is resolved against the installed model rather
    # than assumed.
    _ALREADY_FIELDS = (
        "already_depreciated_amount_import",
        "already_depreciated_amount",
    )

    def action_create_assets(self):
        """Create the register in Odoo, with its history already taken.

        Nothing is posted: the GL sheet already carries every depreciation
        entry, and each asset is created declaring that depreciation as
        already taken, so Odoo computes only what is still to come. Assets
        are left in draft for the accountant to confirm.
        """
        self.ensure_one()
        if self.state not in ("checked", "done"):
            raise UserError(_(
                "Run the checks first, so the accounts the assets post to "
                "exist."))
        if "account.asset" not in self.env:
            raise UserError(_(
                "The Assets app is not installed, so there is nowhere to put "
                "the register."))

        Asset = self.env["account.asset"]
        already = next(
            (f for f in self._ALREADY_FIELDS if f in Asset._fields), None)
        if not already:
            raise UserError(_(
                "This version of the Assets app has no field for depreciation "
                "already taken, so importing the register would re-post "
                "history that the GL sheet already contains. Fields "
                "available: %s",
                ", ".join(sorted(f for f in Asset._fields if "depreciat" in f))))

        Account = self.env["account.account"]
        todo = self.asset_ids.filtered(lambda a: a.status == "new")
        missing = todo.filtered(lambda a: not a.category_id)
        if missing:
            raise UserError(_(
                "These assets have no category mapping: %s",
                ", ".join(missing.mapped("name"))))

        # Resolve the project again here rather than trusting what staging
        # found. The analytic accounts are usually created after the first
        # parse, so a record staged before they existed carries no project,
        # and an asset created untagged stays untagged - re-parsing does not
        # reach back into one already created.
        places = {
            (m.location or "").strip().lower(): m
            for m in self.env["seq.gl.asset.location"].search([])
        }
        Analytic = self.env["account.analytic.account"]

        def project(stage):
            if stage.analytic_account_id:
                return stage.analytic_account_id
            place = places.get((stage.location or "").strip().lower())
            if not (place and place.project_name):
                return Analytic
            found = Analytic.search([("name", "=", place.project_name)], limit=1)
            if found:
                stage.analytic_account_id = found
            return found

        cache = {}

        def account(code):
            if code not in cache:
                found = Account.search([("code", "=", code)], limit=1)
                if not found:
                    raise UserError(_(
                        "Account %s does not exist. Apply the accounts "
                        "first.", code))
                cache[code] = found
            return cache[code]

        created = untagged = 0
        for stage in todo:
            cat = stage.category_id
            analytic = project(stage)
            vals = {
                "name": stage.name,
                "original_value": stage.original_value,
                "acquisition_date": stage.acquisition_date,
                "account_asset_id": account(cat.asset_code).id,
                "account_depreciation_id": account(cat.depreciation_code).id,
                "account_depreciation_expense_id": account(cat.expense_code).id,
                "journal_id": self.general_journal_id.id,
                "method": "linear",
                "method_number": cat.method_number,
                "method_period": "1",
                already: stage.accumulated,
            }
            if "prorata_computation_type" in Asset._fields:
                vals["prorata_computation_type"] = "constant_periods"
            if analytic and "analytic_distribution" in Asset._fields:
                vals["analytic_distribution"] = {str(analytic.id): 100.0}
            elif stage.location:
                untagged += 1
            stage.asset_id = Asset.create(vals)
            stage.status = "existing"
            created += 1

        note = _(
            "Created %(n)s assets, in draft, carrying %(acc)s of depreciation "
            "already taken. %(flag)s need review before they are confirmed.",
            n=created,
            acc=f"{sum(todo.mapped('accumulated')):,.2f}",
            flag=self.asset_flagged)
        if untagged:
            note += _(
                " %(u)s have a location but no analytic account, so their "
                "depreciation is not attributed to a project. Create the "
                "analytic accounts and these assets will need tagging by "
                "hand.", u=untagged)
        self._relog(note)
        return True

    # ------------------------------------------------------------------- log

    def _relog(self, extra=None):
        parts = [
            _("Accounts: %s (%s need a decision)",
              len(self.account_ids), self.decide_count),
            _("Entries: %s new, %s already imported, %s changed upstream",
              self.entry_new, self.entry_existing, self.entry_changed),
            _("Lines: %s", len(self.line_ids)),
            _("Assets: %s to create, %s need review",
              self.asset_new, self.asset_flagged),
        ]
        if extra:
            parts.append(extra)
        self.log = "\n".join(parts)
