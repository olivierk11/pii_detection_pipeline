"""
config.py - Central configuration: expected schema, validation thresholds and regex patterns.

Keeping every rule in one place means the profiler, validator and cleaner all agree
on what "valid" means, and a rule change only has to be made once.
"""
import re

# ---------------------------------------------------------------------------
# Schema
# ---------------------------------------------------------------------------
EXPECTED_COLUMNS = [
    "customer_id", "first_name", "last_name", "email", "phone",
    "date_of_birth", "address", "income", "account_status", "created_date",
]

EXPECTED_TYPES = {
    "customer_id": "integer",
    "first_name": "string",
    "last_name": "string",
    "email": "string",
    "phone": "string",
    "date_of_birth": "date",
    "address": "string",
    "income": "numeric",
    "account_status": "string (categorical)",
    "created_date": "date",
}

# ---------------------------------------------------------------------------
# Validation thresholds (from the project brief)
# ---------------------------------------------------------------------------
NAME_MIN_LEN, NAME_MAX_LEN = 2, 50
ADDRESS_MIN_LEN, ADDRESS_MAX_LEN = 10, 200
INCOME_MIN, INCOME_MAX = 0, 10_000_000
MAX_AGE_YEARS = 150
VALID_STATUSES = {"active", "inactive", "suspended"}

# Values that should be treated as "missing" even though the cell is not empty
NULL_TOKENS = {"", "n/a", "na", "null", "none", "nan", "-", "?"}

# Address values that are syntactically present but carry no real information
PLACEHOLDER_ADDRESSES = {"1 a st", "n/a", "unknown", "none", "tbd"}

# ---------------------------------------------------------------------------
# Regex patterns
# ---------------------------------------------------------------------------
# Strict email: local@domain.tld, no spaces, at least one dot in the domain
EMAIL_RE = re.compile(
    r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}$"
)

# Normalised phone target format
PHONE_STANDARD_RE = re.compile(r"^\d{3}-\d{3}-\d{4}$")

# Names: letters, optionally joined by a single space, apostrophe or hyphen
# (so "O'Brien", "Mary-Jane" and "De La Cruz" are allowed, "O'Br13n" is not)
NAME_RE = re.compile(r"^[A-Za-z]+(?:[ '\-][A-Za-z]+)*$")

ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
INTEGER_RE = re.compile(r"^\d+$")

# Email local part shaped like first.last<digits> (used to recover corrupted names)
EMAIL_NAME_RE = re.compile(r"^([a-z]+)\.([a-z]+)(\d*)@")

# Date formats we know how to interpret, tried in order.
# Slash dates are tried US-first (MM/DD/YYYY) because the addresses are US addresses.
DATE_FORMATS = [
    ("%Y-%m-%d", "YYYY-MM-DD"),
    ("%B %d, %Y", "Month D, YYYY"),
    ("%m/%d/%Y", "MM/DD/YYYY"),
    ("%d/%m/%Y", "DD/MM/YYYY"),
    ("%d-%m-%Y", "DD-MM-YYYY"),
]
