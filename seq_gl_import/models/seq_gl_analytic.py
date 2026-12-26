"""Tag journal items to their project, as part of the import.

This was ops/setup_analytic.py, run by hand after every import. The rules are
unchanged; what changed is when they run. Tagging now happens at the end of
Create entries, before anything can be posted, and a daily cron sweeps up
whatever arrives another way.

The one thing that had to survive the move is the report. 9451 ACCOUNT
PAYABLES JACOB's BAY once fell through every rule and left 514,640,000.00
untagged; that was caught only because the script printed an unallocated
section and a person read it. So an account no rule matches is counted,
named in the log at warning level, and shown on the import's Report tab -
silence here is the expensive failure, not a wrong guess.

Rules live as constants for now. If the accountant ever needs to change one
himself they move to a data table, as the account map already did.
"""

import logging

from odoo import _, api, models

_logger = logging.getLogger(__name__)

PLAN_NAME = "Project"
PROJECTS = [
    ("ARU", "Arusha"),
    ("ALB", "Ali Baba"),
    ("JCB", "Jacobs Bay"),
    ("RAY", "Rayyan Garki"),
]

# Reported below the project blocks, so they carry no analytic at all.
# 4370 and 4390 are Note 13 depreciation. 2011 OTHER INCOME sits at SOPL
# row 39, between "Gross Profit" and "Gross Profit Before Depreciation" -
# outside the three project blocks, the same as depreciation. Listing it
# here is what tells the difference between a deliberate gap and a rule
# that failed to match. 2010 CONSTRUCTION CONTRACT REVENUE is deliberately
# NOT listed: it is nil today, and if it ever carries a balance it should
# surface as unmatched rather than be assumed company-level.
NO_ANALYTIC = {"4370", "4390", "2011"}

# Accounts naming two projects: tag to whoever HOLDS the balance.
ACCOUNT_OVERRIDE = {
    "7375": "Arusha",       # Loan to Jacobs Bay from Arusha
    "7377": "Arusha",       # Loan to Ali Baba from Arusha
    "9550": "Jacobs Bay",   # Loan from Arusha to Jacobs Bay
    "9551": "Ali Baba",     # Loan from Arusha to Ali Baba
    # Company-level costs the accountant reports inside Note 6,
    # "Operating expenses - Arusha", so they follow him there.
    "4225": "Arusha",
    "4240": "Arusha",
    "4263": "Arusha",
}

# The accountant writes a property both ways - "JACOBS BAY" on the revenue
# account, "JACOB's BAY" on the payables one - so apostrophes come out of
# both sides before matching.
APOSTROPHES = str.maketrans("", "", "'\u2018\u2019\u02bc`")

# Longest and most specific first; Arusha last so the loan names above never
# win on a stray match.
NAME_RULES = [
    ("ali baba", "Ali Baba"),
    ("jacobs bay", "Jacobs Bay"),
    ("rayyan", "Rayyan Garki"),
    ("arusha", "Arusha"),
]

# Keyed on the BANK ACCOUNT the entry touched, not on the journal it was
# filed in. Keying on the journal made the tagging depend on journals being
# created before the entries, which they were not, so this rule never fired
# once: every bank charge fell through to Arusha. The entry records which
# bank it touched either way, so reading that removes the dependency.
#
# 8437 and 8438 arrived with the November workbook and had no rule at all.
BANK_RULES = {
    "8420": "Arusha",        # Moniepoint - Arusha
    "8438": "Arusha",        # Summit Bank - Arusha
    "8445": "Ali Baba",      # Moniepoint - Ali Baba
    "8436": "Ali Baba",      # Summit Bank - Ali Baba
    "8437": "Jacobs Bay",    # Summit Bank - Jacobs Bay
    "8440": "Rayyan Garki",  # Moniepoint - Rayyan
}

# Kept for lines that did not come from an import and so have no entry to
# read a bank off; the codes are the journals that mirror the banks above.
JOURNAL_RULES = {
    "MPARU": "Arusha",
    "SUMAR": "Arusha",
    "MPALI": "Ali Baba",
    "SUMAB": "Ali Baba",
    "SUMJB": "Jacobs Bay",
    "MPRAY": "Rayyan Garki",
}

# After the journal rules. Charges on a property's own account follow that
# property; charges on the company-level banks have no property, and Note 6
# puts them in Arusha.
ACCOUNT_FALLBACK = {"4475": "Arusha"}

# Balance-sheet accounts that belong to a project. Banks, equity, tax and
# control accounts are out of scope: the expense side of a payment carries
# the analytic, the bank side does not.
PROJECT_BS = {
    "7200", "7375", "7377", "7378",
    "9300", "9450", "9451", "9452", "9454", "9550", "9551",
}


def norm(text):
    return (text or "").lower().translate(APOSTROPHES)


def in_scope(code):
    return (code and code[0] in "1234") or code in PROJECT_BS


def rule_for(code, name, journal_code, bank_code=None):
    """Which project a line belongs to, and which rule said so.

    bank_code is the single bank the line's entry touched, where there was
    exactly one. An entry spanning several banks has no one property, so it
    falls through to the note 6 fallback, as it should.
    """
    if code in ACCOUNT_OVERRIDE:
        return ACCOUNT_OVERRIDE[code], "override"
    low = norm(name)
    for key, project in NAME_RULES:
        if norm(key) in low:
            return project, "account name"
    if bank_code in BANK_RULES:
        return BANK_RULES[bank_code], "bank"
    if journal_code in JOURNAL_RULES:
        return JOURNAL_RULES[journal_code], "journal"
    if code in ACCOUNT_FALLBACK:
        return ACCOUNT_FALLBACK[code], "note 6 fallback"
    return None, None


class AccountMoveLine(models.Model):
    _inherit = "account.move.line"

    @api.model
    def _seq_gl_projects(self, create=True):
        """The project analytic accounts, by name, creating any that are missing."""
        Plan = self.env["account.analytic.plan"]
        Analytic = self.env["account.analytic.account"]
        plan = Plan.search([("name", "=", PLAN_NAME)], limit=1)
        if not plan:
            if not create:
                return {}
            plan = Plan.create({"name": PLAN_NAME})
            _logger.info("seq_gl_import: created analytic plan %s", PLAN_NAME)
        out = {}
        for code, name in PROJECTS:
            found = Analytic.search(
                [("name", "=", name), ("plan_id", "=", plan.id)], limit=1)
            if not found and create:
                found = Analytic.create({
                    "name": name, "code": code, "plan_id": plan.id,
                    "company_id": self.env.company.id,
                })
                _logger.info("seq_gl_import: created analytic account %s %s",
                             code, name)
            if found:
                out[name] = found
        return out

    @api.model
    def _seq_gl_tag_projects(self, lines=None):
        """Tag untagged lines to their project. Returns what happened.

        Only ever fills a line that has no distribution, so it is safe to run
        again and will not overwrite a choice someone made by hand.
        """
        if lines is None:
            lines = self.search([("analytic_distribution", "=", False)])
        projects = self._seq_gl_projects()
        if not projects:
            return {"tagged": 0, "unmatched": {}, "below": 0, "out_of_scope": 0}

        # Which bank each imported entry touched, so the rule does not need
        # the move to be filed in a bank journal.
        banks = {}
        for entry in self.env["seq.gl.import.entry"].search(
                [("move_id", "!=", False), ("bank_codes", "!=", False)]):
            codes = [c.strip() for c in entry.bank_codes.split(",") if c.strip()]
            if len(codes) == 1:
                banks[entry.move_id.id] = codes[0]

        tagged = below = out_of_scope = 0
        unmatched = {}
        by_project = {}
        for line in lines:
            code = line.account_id.code or ""
            if not in_scope(code):
                out_of_scope += 1
                continue
            if code in NO_ANALYTIC:
                below += 1
                continue
            name, _how = rule_for(code, line.account_id.name,
                                  line.journal_id.code, banks.get(line.move_id.id))
            account = projects.get(name) if name else None
            if not account:
                key = (code, line.account_id.name or "")
                entry = unmatched.setdefault(key, [0, 0.0])
                entry[0] += 1
                entry[1] += line.debit + line.credit
                continue
            line.analytic_distribution = {str(account.id): 100.0}
            by_project[name] = by_project.get(name, 0) + 1
            tagged += 1

        if unmatched:
            # Loud on purpose: an account nothing matches is money leaving the
            # project reporting without saying so.
            _logger.warning(
                "seq_gl_import: %s line(s) on %s account(s) matched no project "
                "rule and are untagged: %s",
                sum(v[0] for v in unmatched.values()), len(unmatched),
                "; ".join(f"{c} {n} ({v[0]} lines, {v[1]:,.2f})"
                          for (c, n), v in sorted(unmatched.items())))
        return {
            "tagged": tagged, "unmatched": unmatched, "below": below,
            "out_of_scope": out_of_scope, "by_project": by_project,
        }

    @api.model
    def _seq_gl_cron_tag_projects(self):
        """Daily sweep for anything that arrived outside the import."""
        result = self._seq_gl_tag_projects()
        if result["tagged"] or result["unmatched"]:
            _logger.info(
                "seq_gl_import cron: tagged %s line(s); %s left unmatched",
                result["tagged"], sum(v[0] for v in result["unmatched"].values()))
        return True


def summarise(result):
    """One line per project, then whatever matched nothing."""
    parts = []
    for name, count in sorted(result.get("by_project", {}).items(),
                              key=lambda kv: -kv[1]):
        parts.append(_("%(n)s to %(p)s", n=count, p=name))
    line = _("Tagged %(t)s line(s)", t=result["tagged"])
    if parts:
        line += " (" + ", ".join(parts) + ")"
    if result["below"]:
        line += _("; %(b)s left untagged below the project blocks",
                  b=result["below"])
    if result["unmatched"]:
        line += _("; %(u)s line(s) on %(a)s account(s) matched no rule: %(w)s",
                  u=sum(v[0] for v in result["unmatched"].values()),
                  a=len(result["unmatched"]),
                  w="; ".join(f"{c} {n}" for (c, n) in sorted(result["unmatched"])))
    return line
