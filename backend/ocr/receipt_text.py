"""Turning OCR detections into the three fields the app stores.

Everything here is deterministic Python, deliberately. A 0.5B extraction model is
good at copying a span it can see and bad at reformatting it: benchmarking three
different small models showed each one reading a date correctly and then emitting
it in the wrong format, or doing 12-hour arithmetic wrong. So the model is only
ever asked "which characters are the date", and the parsing, the AM/PM
resolution and the currency handling happen here where they are testable.

See backend/bench/compare_pipelines.py for the measurements behind that split.
"""
import datetime
import re
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

# Detections below this confidence are dropped before the text is assembled.
MIN_OCR_CONF = 0.5

# Rows are grouped by vertical centre within this fraction of the image height.
ROW_TOLERANCE = 0.01


def assemble_text(lines: list[dict], height: int, tol_frac: float = ROW_TOLERANCE) -> str:
    """Sort OCR detections top-to-bottom and rejoin same-row ones with a tab.

    Receipts are label/value pairs laid out in columns. Feeding the detections in
    raw detector order shreds those pairs apart, and nothing downstream can
    recover the association once it is gone.

    Each element of `lines` is {"text", "conf", "x0", "cy"} with cy/x0 in pixels
    measured from the top-left, which is what every OCR engine here is adapted to
    produce.
    """
    kept = [ln for ln in lines if ln["conf"] >= MIN_OCR_CONF and ln["text"].strip()]
    kept.sort(key=lambda ln: ln["cy"])

    rows: list[dict] = []
    tol = max(tol_frac * height, 1.0)
    for ln in kept:
        if rows and abs(ln["cy"] - rows[-1]["cy"]) <= tol:
            rows[-1]["items"].append(ln)
            rows[-1]["cy"] = sum(i["cy"] for i in rows[-1]["items"]) / len(rows[-1]["items"])
        else:
            rows.append({"cy": ln["cy"], "items": [ln]})

    out = []
    for row in rows:
        row["items"].sort(key=lambda ln: ln["x0"])
        out.append("\t".join(i["text"].strip() for i in row["items"]))
    return "\n".join(out)


# --- Field normalisation -----------------------------------------------------

# Day-first: these are Malaysian receipts, so 05-09-2026 is 5 September. This is
# an ordered list rather than a heuristic on purpose — if the locale ever
# changes, reorder it here instead of guessing per receipt.
_DATE_FORMATS = [
    "%d/%m/%Y", "%d-%m-%Y", "%Y-%m-%d", "%Y/%m/%d",
    "%d/%m/%y", "%d-%m-%y", "%d %b %Y", "%d %B %Y",
    "%b %d, %Y", "%B %d, %Y", "%d.%m.%Y",
]

# A date more than a day ahead, or implausibly far back, is a misread rather
# than a real transaction. Returning nothing beats storing a wrong year.
_MIN_YEAR = 2000
_FUTURE_TOLERANCE = datetime.timedelta(days=1)


def normalise_date(value, today: datetime.date | None = None) -> str | None:
    """Parse a date span copied off a receipt into DD/MM/YYYY, or None."""
    if not value or not isinstance(value, str):
        return None
    raw = value.strip()
    if not raw:
        return None

    parsed = None
    for fmt in _DATE_FORMATS:
        try:
            parsed = datetime.datetime.strptime(raw, fmt).date()
            break
        except ValueError:
            continue

    if parsed is None:
        # The span often carries more than the date — "05-09-2026 07:35 PM".
        match = re.search(r"(\d{1,2})[/\-.](\d{1,2})[/\-.](\d{2,4})", raw)
        if match:
            d, m, y = match.groups()
            y = ("20" + y) if len(y) == 2 else y
            try:
                parsed = datetime.date(int(y), int(m), int(d))
            except ValueError:
                return None
        else:
            match = re.search(r"(\d{4})-(\d{2})-(\d{2})", raw)
            if not match:
                return None
            y, m, d = match.groups()
            try:
                parsed = datetime.date(int(y), int(m), int(d))
            except ValueError:
                return None

    today = today or datetime.date.today()
    if parsed.year < _MIN_YEAR or parsed > today + _FUTURE_TOLERANCE:
        return None
    return parsed.strftime("%d/%m/%Y")


def normalise_time(value) -> str | None:
    """Parse a time span into HH:MM:SS, resolving 12-hour spans like '07:35 PM'."""
    if not value or not isinstance(value, str):
        return None
    raw = value.strip().upper()
    match = re.search(r"(\d{1,2}):(\d{2})(?::(\d{2}))?\s*(AM|PM)?", raw)
    if not match:
        return None

    hh, mm, ss, meridiem = match.groups()
    hh, mm, ss = int(hh), int(mm), int(ss or 0)
    if meridiem == "PM" and hh != 12:
        hh += 12
    elif meridiem == "AM" and hh == 12:
        hh = 0
    if not (0 <= hh < 24 and 0 <= mm < 60 and 0 <= ss < 60):
        return None
    return f"{hh:02d}:{mm:02d}:{ss:02d}"


# Above this, assume a misread (a reference number caught by the money regex)
# rather than a genuinely enormous receipt.
MAX_AMOUNT = Decimal("100000")


def normalise_amount(value) -> str | None:
    """Strip currency and separators, return a positive 2dp decimal string.

    Decimal, never float: this is money, and it is stored as cents downstream.
    """
    if value is None:
        return None
    raw = re.sub(r"[^\d.,\-]", "", str(value).strip()).lstrip("-")
    if not raw:
        return None

    # Whichever separator comes last is the decimal mark; the other groups digits.
    if "," in raw and "." in raw:
        raw = raw.replace(",", "") if raw.rfind(".") > raw.rfind(",") else raw.replace(".", "").replace(",", ".")
    elif "," in raw:
        raw = raw.replace(",", ".") if len(raw.split(",")[-1]) == 2 else raw.replace(",", "")

    try:
        amount = Decimal(raw)
        # Round to cents before the bounds check, and half-up rather than the
        # banker's rounding f"{...:.2f}" would apply. Two reasons: Dart mirrors
        # this rule in receipt_rules.normaliseAmount and the two must agree, and
        # rounding afterwards let "0.005" pass the "> 0" test and then come back
        # as the zero amount "0.00".
        amount = amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    except InvalidOperation:
        return None
    if not (0 < amount <= MAX_AMOUNT):
        return None
    return f"{amount:.2f}"


# --- Amount recovery ---------------------------------------------------------
#
# A span-copying model misses a total that carries no "total" label — the
# headline figure on an e-wallet payment screen. Recovering it from the OCR text
# is cheap, but "largest number on the receipt" is a trap: any receipt that also
# prints an account balance, cash tendered, or a credit limit has a larger number
# on it than the amount actually paid. Measured on synthetic layouts, the naive
# rule scored 2/9 and the guarded one below 9/9
# (backend/bench/compare_pipelines.py --probe-amount-fallback).

CURRENCY_RE = r"(?:RM|MYR|SGD|USD|EUR|GBP|\$|€|£)"

# Money looks like 1,234.56 or 12.50 — the two decimals are what keep quantities,
# table numbers, years and reference codes out of the candidate pool.
MONEY_RE = re.compile(r"-?\d{1,3}(?:,\d{3})*\.\d{2}\b|-?\d+\.\d{2}\b")

TOTAL_LABELS = (
    "grand total", "grandtotal", "total accounts receivable", "amount payable",
    "amount paid", "payment amount", "total amount", "nett total", "net total",
    "total due", "you paid", "total", "amount", "jumlah", "amaun", "bayaran",
)

# Lines whose number is emphatically not what the customer paid. This list is
# Malaysian-receipt-shaped; extend it as new formats turn up.
EXCLUDE_LABELS = (
    "balance", "baki", "change", "kembalian", "cash", "tunai", "tendered",
    "available", "credit limit", "points", "point", "mata", "saving", "savings",
    "discount", "diskaun", "rebate", "deposit", "wallet balance", "outstanding",
    "previous", "opening", "closing", "reward", "bonus", "fee", "fees", "caj",
    "promotion", "cashback",
)

# A status on a row of its own names the figure directly above it. E-wallet
# receipts headline "RM 4.00" with "Paid" underneath and print no "total"
# anywhere, so without this the headline is just one more loose value.
PAID_STATUSES = (
    "paid", "payment successful", "payment success", "transaction successful",
    "successful", "payment completed", "pembayaran berjaya", "berjaya",
)

# Below one of these the screen is advertising: a "Deals near you" carousel
# prints its own RM prices, and the largest of them used to beat the real
# amount. Only unlabelled values are dropped after the marker, because a printed
# receipt can say "10% OFF" on a line above its labelled TOTAL.
AD_MARKERS = (
    "% off", "deals near you", "deals for you", "buy & win", "sponsored",
    "recommended for you", "you may also like",
)


def _is_status_row(line: str) -> bool:
    return line.strip().lower().rstrip("!.") in PAID_STATUSES


def _money_in(text: str) -> list[Decimal]:
    """The money values on a line, as positive Decimals.

    Every candidate goes through normalise_amount, so anything it rejects — a
    zero, or a figure above MAX_AMOUNT that is really a reference number — is
    dropped here instead of poisoning the max() below: a single implausible
    token used to make amount_from_text return nothing at all, even when the
    real total was sitting in the same pool. Dart's receipt_rules._moneyIn
    filters the same way, which is why it did not have that bug.
    """
    values = []
    for match in MONEY_RE.findall(text):
        normalised = normalise_amount(match)
        if normalised is not None:
            values.append(Decimal(normalised))
    return values


def amount_from_text(ocr_text: str, guarded: bool = True) -> str | None:
    """Recover the paid amount from assembled OCR text.

    guarded=False is the plain "largest money value" rule, kept so the
    difference stays measurable. guarded=True prefers a line that labels itself
    a total and, before falling back to a maximum, drops the lines that label
    themselves a balance, change, or anything else that is not the amount paid.
    """
    labelled: list[Decimal] = []
    loose: list[Decimal] = []

    lines = ocr_text.splitlines()
    in_ads = False
    for index, line in enumerate(lines):
        if any(marker in line.lower() for marker in AD_MARKERS):
            in_ads = True

        # "Paid" alone on a row labels the figure above it — the same pairing as
        # below, with the label underneath instead of on top.
        if (_is_status_row(line)
                and index > 0
                and not any(l in lines[index - 1].lower() for l in EXCLUDE_LABELS)):
            labelled.extend(_money_in(lines[index - 1]))

        # A row that names a total but carries no figure is a label for the row
        # under it — "Payment Amount (MYR)" above a bare "40.00". The row that
        # supplies the figure has to clear the exclusion list too, or a
        # "Wallet Balance  RM 250.00" sitting between the label and the real
        # total is adopted as the total.
        low_only = line.lower()
        if (not _money_in(line)
                and any(l in low_only for l in TOTAL_LABELS)
                and not any(l in low_only for l in EXCLUDE_LABELS)
                and index + 1 < len(lines)
                and not any(l in lines[index + 1].lower() for l in EXCLUDE_LABELS)):
            labelled.extend(_money_in(lines[index + 1]))


        line_has_currency = re.search(CURRENCY_RE, line, re.IGNORECASE) is not None
        low_line = line.lower()
        # assemble_text joins a row's detections with tabs, left to right, so a
        # value's label is the non-numeric text *before* it. Text after it is a
        # different column: on "-RM10.60 <tab> +10 points" the points are a
        # sibling value, not a description of the amount.
        preceding: list[str] = []

        for cell in (c for c in line.split("\t") if c.strip()):
            values = _money_in(cell)
            if not values:
                preceding.append(cell)
                continue

            if not guarded:
                if line_has_currency or any(l in low_line for l in TOTAL_LABELS):
                    loose.extend(values)
                continue

            context = " ".join(preceding + [cell]).lower()
            is_total = any(label in context for label in TOTAL_LABELS)

            # A bare "186.75" in a column only counts if something names it.
            if not (line_has_currency or is_total):
                continue
            # Exclusion outranks the total label: "Total Savings" says both, and
            # it is emphatically not what the customer paid.
            if any(label in context for label in EXCLUDE_LABELS):
                continue
            if is_total:
                labelled.extend(values)
            elif not in_ads:
                loose.extend(values)

    pool = labelled or loose
    if not pool:
        return None
    return normalise_amount(max(pool))


# --- Assembling the app's answer ---------------------------------------------

_CURRENCY_NAMES = {
    "RM": "RM", "MYR": "RM", "$": "$", "USD": "USD", "SGD": "SGD",
    "EUR": "EUR", "€": "EUR", "GBP": "GBP", "£": "GBP",
}
DEFAULT_CURRENCY = "RM"


def _currency_label(value) -> str:
    if isinstance(value, str):
        token = value.strip().upper()
        if token in _CURRENCY_NAMES:
            return _CURRENCY_NAMES[token]
    return DEFAULT_CURRENCY


AMOUNT_FALLBACK_MODES = ("guarded", "naive", "off")


def build_result(extracted: dict, ocr_text: str,
                 amount_fallback: str = "guarded") -> dict:
    """Map a model's raw extraction onto {'date', 'time', 'amount'}.

    Returns the shape the rest of the app already consumes: DD/MM/YYYY,
    HH:MM:SS and an amount string like 'RM 186.75'. A field that cannot be
    parsed comes back as None rather than as a guess — main.extract_data_from_image
    fills a missing date/time with 'now', and the user confirms everything in the
    UI regardless, so a visible gap is strictly better than a wrong number.

    [amount_fallback] is one of AMOUNT_FALLBACK_MODES and decides how to recover
    an amount the extraction did not produce: "guarded" and "naive" are the two
    rules in amount_from_text, and "off" leaves the field empty instead. It is
    the mode string rather than a boolean so that "off" is expressible at all —
    as a boolean it collapsed into "guarded" and did nothing.
    """
    if not isinstance(extracted, dict):
        extracted = {}

    # A span-copier hands back the whole "20/04/2026 13:08:11" run under whichever
    # field matched first and leaves the other empty, so each falls back to the
    # other's span. The regexes cannot cross-match: dates need / - . separators
    # and times need a colon.
    date_span = extracted.get("date")
    time_span = extracted.get("time")
    date = normalise_date(date_span) or normalise_date(time_span)
    time_value = normalise_time(time_span) or normalise_time(date_span)

    amount = normalise_amount(extracted.get("amount") or extracted.get("total_amount"))
    if amount is None and amount_fallback != "off":
        # Only when the model found nothing usable. A recovered amount must never
        # overwrite one the model actually read, or this would override correct
        # answers as readily as missing ones.
        amount = amount_from_text(ocr_text, guarded=amount_fallback != "naive")

    result = {"date": date, "time": time_value, "amount": None}
    if amount is not None:
        result["amount"] = f"{_currency_label(extracted.get('currency'))} {amount}"
    return result
