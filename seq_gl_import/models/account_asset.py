"""Keep imported assets from posting depreciation the GL already carries.

The accountant's decision, December 2026: the GL stays authoritative for
depreciation. He computes it on the FAR sheet by hand and journals the
result, and the workbook's figure is what reaches the client's statements.
The assets created here mirror that same register, so they exist to say what
the company owns and where it sits - not to post.

Confirming one would post depreciation a second time. The two sources agree
to the kobo today (14,290,563.00 in the GL, the TB, the FAR and Note 13), so
the duplicate would be invisible in any reconciliation against the workbook:
the accounts would simply be double the truth.

Odoo would also not reproduce his figures. Computing strictly at 20 percent
it charges 14,747,396.34 to 30 November, 456,833.33 more, all of it in the
five rows the register hand-calculates - the ERP licence never amortised,
the televisions never started, two batteries a month short, the scaffold a
month over. Four of the five are under-charges, so the difference is worth
raising with him, but it is his call and not something to let happen by
accident.

If he ever agrees that Odoo should own depreciation, set the system
parameter below. The import must stop importing those lines in the same
breath, or the double count simply moves.
"""

from odoo import _, models
from odoo.exceptions import UserError

ALLOW = "seq_gl_import.assets_may_post"

# Anything that is not these means the asset has started depreciating.
RESTING = ("draft", "model")


class AccountAsset(models.Model):
    _inherit = "account.asset"

    def write(self, vals):
        """Block the move out of draft, whichever button got us here.

        Guarding the state rather than validate() keeps this working across
        versions, where the confirming method has been renamed more than
        once.
        """
        state = vals.get("state")
        if state and state not in RESTING:
            allowed = self.env["ir.config_parameter"].sudo().get_param(ALLOW)
            if not allowed or allowed in ("0", "False", "false"):
                blocked = self.env["seq.gl.import.asset"].search(
                    [("asset_id", "in", self.ids)]).asset_id
                if blocked:
                    raise UserError(_(
                        "These assets came from the fixed asset register and "
                        "are a record of what the company owns, not a source "
                        "of postings: %(names)s\n\n"
                        "The GL import already posts the depreciation they "
                        "describe, from the accountant's own figures. "
                        "Confirming them would post it a second time, and "
                        "because both sources agree to the kobo the "
                        "duplicate would not show up in any reconciliation "
                        "against the workbook.\n\n"
                        "If the accountant has agreed that Odoo should own "
                        "depreciation from now on, set the system parameter "
                        "'%(param)s' to 1. The import has to stop importing "
                        "those lines at the same time, or the double count "
                        "just moves.",
                        names=", ".join(blocked.mapped("name")[:6]),
                        param=ALLOW,
                    ))
        return super().write(vals)
