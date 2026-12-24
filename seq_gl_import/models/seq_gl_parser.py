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


# --- FAR (Fixed Assets Register) -------------------------------------------
#
# The register reconciles to the ledger on every total: cost to 6600+6950+6550,
# accumulated depreciation to 6600-010+6950-010, the annual charge to Note 13
# and to the 4370/4390 GL lines. It does NOT reconcile line by line: two of its
# rows each merge two purchases made eighteen days apart, and the three August
# 2025 items reach the GL as one undated brought-forward figure. So the
# register, not the GL, is what the assets are built from.
#
# One rule explains ten of its fifteen rows to the kobo: FAR_RATE a year,
# charged monthly, from the month of purchase through FAR_CUTOFF. The other
# five are hand-calculated and do not follow it, so every row carries the
# months it was actually charged and the months the rule expects, and the
# wizard shows the difference rather than quietly adopting it.

FAR_RATE = 0.20
FAR_CUTOFF = date(2026, 9, 30)

FAR_CATEGORIES = (
    (re.compile(r"OFFICE\s+EQUIPMENT", re.I), "office_equipment"),
    (re.compile(r"FURNITURE", re.I), "ffe"),
    (re.compile(r"PLANT\s+AND\s+MACHINERY", re.I), "plant"),
    (re.compile(r"COMPUTER\s+SOFTWARE", re.I), "software"),
)
FAR_DATE = re.compile(r"^(\d{1,2})\.(\d{1,2})\.(\d{4})$")
# "FIXED ASSETS REGISTER AS AT 30TH NOVEMBER 2026"
FAR_AS_AT = re.compile(
    r"AS\s+AT\s+(\d{1,2})(?:ST|ND|RD|TH)?\s+([A-Za-z]+),?\s+(\d{4})", re.I)
MONTH_NAMES = {m.lower(): i for i, m in enumerate(calendar.month_name) if m}
FAR_SKIP = re.compile(r"^(total|grand total|s/n|ref\.?\s*no)", re.I)


def far_cutoff(rows):
    """The date the register is drawn to, taken from its own heading.

    Hardcoding this was wrong: the cutoff moves every time the accountant
    issues a new period, and a stale one makes every asset look like it was
    over-charged by however many months have passed.
    """
    for row in rows[:8]:
        for cell in row:
            if not isinstance(cell, str):
                continue
            hit = FAR_AS_AT.search(cell)
            if not hit:
                continue
            day, month, year = hit.groups()
            number = MONTH_NAMES.get(month.lower())
            if number:
                return date(int(year), number, int(day))
    return None


def far_category(text):
    for rx, slug in FAR_CATEGORIES:
        if rx.search(text or ""):
            return slug
    return None


def far_months_charged(cost, annual, rate=FAR_RATE):
    """How many months of charge the figure in the sheet actually represents."""
    if not cost or not rate:
        return 0.0
    return round(annual / (cost * rate / 12.0), 4)


def far_months_expected(purchase, cutoff=FAR_CUTOFF):
    """Months the rule expects: month of purchase through the cutoff month."""
    if not purchase:
        return 0
    if purchase.year < cutoff.year:
        return cutoff.month
    if purchase.year > cutoff.year:
        return 0
    return max(0, cutoff.month - purchase.month + 1)


def parse_far(sheet, rate=FAR_RATE, cutoff=None):
    """Yield one dict per asset in the FIXED ASSETS REGISTER sheet.

    Rows carry a variable number of leading text cells - most have Location
    and Description, the software row has only a Description - so the date of
    purchase is used as the anchor and the text read backwards from it.
    """
    rows = list(sheet.iter_rows(values_only=True))
    if cutoff is None:
        cutoff = far_cutoff(rows) or FAR_CUTOFF
    category = None
    for row in rows:
        cells = list(row)
        texts = [
            _s(c) for c in cells[:6]
            if isinstance(c, str) and _s(c) and "N=" not in c and not FAR_SKIP.match(_s(c))
        ]
        found = next((far_category(t) for t in texts if far_category(t)), None)
        if found:
            category = found
            continue
        if not category or not texts:
            continue
        hit = FAR_DATE.match(texts[-1])
        if not hit:
            continue
        nums = [c for c in cells if isinstance(c, (int, float)) and not isinstance(c, bool)]
        if len(nums) < 12:
            continue
        d, m, y = (int(x) for x in hit.groups())
        purchase = date(y, m, d)
        opening, additions, balance = nums[0], nums[1], nums[4]
        open_acc, annual, accumulated, book = nums[5], nums[6], nums[7], nums[11]
        cost = round(opening + additions, 2)
        charged = far_months_charged(cost, annual, rate)
        expected = far_months_expected(purchase, cutoff)
        yield {
            "cutoff": cutoff,
            "category": category,
            "location": texts[0] if len(texts) > 2 else "",
            "name": texts[-2],
            "acquisition_date": purchase,
            "original_value": cost,
            "opening_accumulated": round(open_acc, 2),
            "annual_charge": round(annual, 2),
            "accumulated": round(accumulated, 2),
            "book_value": round(book, 2),
            "months_charged": charged,
            "months_expected": expected,
            "consistent": abs(charged - expected) < 0.02,
            "cost_agrees": abs(cost - balance) < 0.005,
        }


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

# The GL is laid out in period sections - "APRIL - MAY 2026", "JUNE- JULY",
# "AUGUST - SEPTEMBER", "OCTOBER - NOVEMBER" - with bank names as sub-headings
# inside them. The section is structural: the accountant physically put the
# entry there. A narration is typed per entry and can be copied from the one
# before, which is how a June-July depreciation entry came to be headed
# "Apr - May 2026". So only a heading that is nothing but a period updates
# the section, and bank sub-headings leave it alone. The year is often left
# off, and is taken from the last date seen on a line.
PERIOD_SECTION = re.compile(
    rf"^\s*({_M})[a-z]*\s*(?:-|–|to)\s*({_M})[a-z]*\s*(\d{{4}})?\s*$", re.I)


def section_period(text, year):
    """The last day of a section heading's end month, or None."""
    hit = PERIOD_SECTION.match(_s(text))
    if not hit or not year:
        return None
    start = MONTHS[hit.group(1).lower()[:3]]
    month = MONTHS[hit.group(2).lower()[:3]]
    when = int(hit.group(3)) if hit.group(3) else year
    # "DECEMBER - JANUARY" crosses into the next year. Without this the end
    # month lands eleven months before the start of its own section.
    if month < start:
        when += 1
    return date(when, month, calendar.monthrange(when, month)[1])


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
    section = ""
    section_date = None
    last_year = None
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
                    "section": section,
                    "section_date": section_date,
                    "lines": pending,
                    "first_row": pending[0]["row"],
                    "last_row": row_number,
                }
                pending = []
            if not narration:
                heading = text
                found = section_period(text, last_year)
                if found:
                    section, section_date = text.strip(), found
            continue

        if code and amount is not None:
            when = _d(padded[0]) or _d(padded[1])
            if when:
                last_year = when.year
            pending.append({
                "row": row_number,
                "date": when,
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
