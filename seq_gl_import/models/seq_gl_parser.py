"""Parsing the accountant's workbook.

Kept free of Odoo imports so the rules can be read, and tested, on their own.

Two sheets matter.

TB
    A header row containing "ACCOUNT CODE", then one row per account until
    the codes run out. ACCOUNT CLASS gives the type; AFS (SOPL/SOFP) says
    which statement it belongs to, which is an independent second opinion.

GL
    Every row has the same six columns, and the row's *type* is told by which
    of them are filled:

        col 0  date        col 2  account code
        col 1  date (dup)  col 3  description
                           col 4  signed amount, negative is a credit
                           col 5  a reference, reused and so not an id

        dated row      col 0 set            -> a bank line
        counterpart    col 2 and col 4 set  -> the other side
        narration      col 3 only           -> closes the entry

    A narration-shaped row with nothing accumulated above it is a section
    header ("PROVIDUS BANK 2026"), not a narration, and is ignored.

    Blank rows are decorative. Splitting on them merges 1,084 rows into one
    unbalanced block; splitting on the narration yields 193 entries that each
    net to zero.
"""

import calendar
import hashlib
import re
from datetime import date, datetime

# Odoo account types that live in the profit and loss statement, used to
# cross-check a mapping against the workbook's own AFS column.
PL_TYPES = (
    "income",
    "income_other",
    "expense",
    "expense_direct_cost",
    "expense_depreciation",
)

TB_HEADER_HINT = "ACCOUNT CODE"
TB_COLUMNS = {
    "code": "ACCOUNT CODE",
    "name": "ACCOUNTS DESCRIPTION",
    "klass": "ACCOUNT CLASS",
    "balance": "DR/(CR)",
    "afs": "AFS",
    "note_heading": "NOTE HEADINGS",
    "statement_heading": "SFP/SPL HEADINGS",
}

# Names that hint at a type the ACCOUNT CLASS column cannot express. An
# account matching one of these, whose class only says "expense", is sent to
# the accountant rather than quietly filed as an operating expense.
# Each hint is plausible on only one statement. "Impairment on receivable" is
# a P&L bad-debt expense, correctly typed as an expense, and flagging it would
# be noise; "Account Payables" on the balance sheet is worth a second look.
NAME_HINTS = (
    (re.compile(r"\bACCUM\w*\.?\s*DEPR", re.I), "accumulated depreciation", "SOFP"),
    (re.compile(r"\bDEPR", re.I), "depreciation", "SOPL"),
    (re.compile(r"COST OF (SALE|REVENUE)", re.I), "cost of revenue", "SOPL"),
    (re.compile(r"\bPAYABLE", re.I), "payable", "SOFP"),
    (re.compile(r"\bRECEIVABLE", re.I), "receivable", "SOFP"),
)


def _s(value):
    """A cell as clean text."""
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def _n(value):
    """A cell as a number, or None when it holds no number."""
    if value is None or isinstance(value, (datetime, date)):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().replace(",", "").replace("\u20a6", "")
    if not text:
        return None
    if text.startswith("(") and text.endswith(")"):
        text = "-" + text[1:-1]
    try:
        return float(text)
    except ValueError:
        return None


def _d(value):
    """A cell as a date, or None."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return None


def clean_code(raw):
    """The workbook's code, reduced to what Odoo accepts.

    Odoo allows letters, digits and dots. The workbook uses a hyphen for
    sub-accounts (6550-010). Stripping it is only a fallback: the four codes
    in use are mapped explicitly in seq.gl.account.map, and anything else
    that needs rewriting should reach the accountant instead of being guessed
    at here.
    """
    return re.sub(r"[^A-Za-z0-9.]", "", _s(raw))


def needs_code_rewrite(raw):
    return clean_code(raw) != _s(raw)


def name_hint(name, afs=""):
    """What an account's name suggests about its type, if anything.

    A hint only counts on the statement where it could mean something, so a
    P&L expense called "impairment on receivable" is not mistaken for a
    balance-sheet receivable.
    """
    for pattern, label, statement in NAME_HINTS:
        if pattern.search(name or "") and (not afs or afs == statement):
            return label
    return ""


def parse_tb(sheet):
    """Yield one dict per account row of the TB sheet."""
    rows = list(sheet.iter_rows(values_only=True))
    header_at = None
    for index, row in enumerate(rows):
        if any(_s(cell).upper() == TB_HEADER_HINT for cell in row):
            header_at = index
            break
    if header_at is None:
        raise ValueError(
            "The TB sheet has no header row. Expected a row containing "
            "'ACCOUNT CODE'."
        )

    header = [_s(cell).upper() for cell in rows[header_at]]
    position = {}
    for key, label in TB_COLUMNS.items():
        if label.upper() in header:
            position[key] = header.index(label.upper())

    for key in ("code", "name", "klass"):
        if key not in position:
            raise ValueError(
                f"The TB sheet is missing its '{TB_COLUMNS[key]}' column."
            )

    def cell(row, key):
        index = position.get(key)
        return row[index] if index is not None and index < len(row) else None

    for row in rows[header_at + 1:]:
        raw_code = _s(cell(row, "code"))
        if not raw_code:
            continue
        yield {
            "raw_code": raw_code,
            "code": clean_code(raw_code),
            "name": _s(cell(row, "name")),
            "account_class": _s(cell(row, "klass")),
            "afs": _s(cell(row, "afs")).upper(),
            "balance": _n(cell(row, "balance")) or 0.0,
            "note_heading": _s(cell(row, "note_heading")),
            "statement_heading": _s(cell(row, "statement_heading")),
        }


MONTHS = {m.lower(): i for i, m in enumerate(calendar.month_abbr) if m}
_M = "|".join(MONTHS)
# "Jan - March 2026", "August - September 2026", "Apr-May 2026", "Sept 2026"
PERIOD_RANGE = re.compile(rf"\b({_M})[a-z]*\s*(?:-|–|to)\s*({_M})[a-z]*\s*(\d{{4}})", re.I)
PERIOD_ONE = re.compile(rf"\b({_M})[a-z]*\s+(\d{{4}})", re.I)

# A real narration begins "Being ...". Anything else closing a block is a
# section header - "PROVIDUS BANK 2026" - which belongs to what comes after,
# not to what came before.
NARRATION_START = ("being", "to record", "represents")


def looks_like_narration(text):
    return (text or "").strip().lower().startswith(NARRATION_START)


def parse_period(text):
    """The last day of the period a narration names, or None.

    "Being Rent expensed for Arusha for Jan - March 2026" dates to
    2026-03-31, which is where the accountant would have posted it.
    """
    match = PERIOD_RANGE.search(text or "")
    if match:
        month, year = MONTHS[match.group(2)[:3].lower()], int(match.group(3))
    else:
        match = PERIOD_ONE.search(text or "")
        if not match:
            return None
        month, year = MONTHS[match.group(1)[:3].lower()], int(match.group(2))
    return date(year, month, calendar.monthrange(year, month)[1])


def parse_gl(sheet):
    """Yield one dict per journal entry of the GL sheet.

    Each carries its narration, the rows that make it up, and the sheet row
    numbers so anything rejected later can be pointed at.
    """
    pending = []
    heading = ""
    row_number = 0
    for row in sheet.iter_rows(values_only=True):
        row_number += 1
        padded = list(row) + [None] * (6 - len(row))
        code = _s(padded[2])
        amount = _n(padded[4])
        text = _s(padded[3])

        is_narration = not code and amount is None and bool(text)
        if is_narration:
            narration = looks_like_narration(text)
            if pending:
                yield {
                    # A header closing a block describes what follows, so the
                    # block takes the heading that opened it instead.
                    "narration": text if narration else heading,
                    "lines": pending,
                    "first_row": pending[0]["row"],
                    "last_row": row_number,
                }
                pending = []
            if not narration:
                heading = text
            continue

        if code and amount is not None:
            pending.append({
                "row": row_number,
                "date": _d(padded[0]) or _d(padded[1]),
                "raw_code": code,
                "code": clean_code(code),
                "name": text,
                "amount": round(amount, 2),
                "ref": _s(padded[5]),
            })

    if pending:
        # The sheet ended without a closing narration.
        yield {
            "narration": "",
            "lines": pending,
            "first_row": pending[0]["row"],
            "last_row": row_number,
        }


def fingerprint(line, occurrence):
    """A stable identity for one GL line.

    Content alone is not enough: 185 line-tuples repeat legitimately in the
    workbook, covering 637 rows - fourteen identical bank-charge lines of
    20.00, thirteen identical VAT charges of 0.75 on one day. Without the
    occurrence index an incremental import would drop 452 real transactions
    as duplicates.
    """
    parts = "|".join([
        line["date"].isoformat() if line.get("date") else "",
        line["code"],
        f"{line['amount']:.2f}",
        (line.get("name") or "").strip().lower(),
    ])
    digest = hashlib.sha1(parts.encode("utf-8")).hexdigest()[:20]
    return f"{digest}:{occurrence}"


def add_fingerprints(entries):
    """Stamp every line of every entry, counting repeats across the file."""
    seen = {}
    for entry in entries:
        for line in entry["lines"]:
            provisional = fingerprint(line, 0).split(":")[0]
            occurrence = seen.get(provisional, 0)
            seen[provisional] = occurrence + 1
            line["fingerprint"] = f"{provisional}:{occurrence}"
    return entries
