"""Shared public creator profiles. No local preferences, counters or browser calls."""

import re
from urllib.parse import urlsplit

CONFIG_SCHEMA = "aurora.public-support.v1"
PATTERNS = {
    "cash.app": r"/\$[A-Za-z][A-Za-z0-9_]{0,29}",
    "venmo.com": r"/(?:u/)?[A-Za-z0-9_-]{1,64}",
    "paypal.me": r"/[A-Za-z0-9]{1,20}",
    "ko-fi.com": r"/[A-Za-z0-9_]{1,64}",
    "buymeacoffee.com": r"/[A-Za-z0-9_]{1,64}",
    "github.com": r"/sponsors/[A-Za-z0-9_-]{1,64}",
}


def public_url(value):
    """Only an explicit public profile URL; no bank details, auth, amount or queries."""
    if value == "":
        return ""
    if (
        type(value) is not str
        or len(value) > 200
        or not value.isascii()
        or not value.isprintable()
        or value != value.strip()
    ):
        raise ValueError("Use a public support profile link.")
    parts = urlsplit(value)
    if (
        parts.scheme != "https"
        or parts.netloc not in PATTERNS
        or parts.query
        or parts.fragment
        or not re.fullmatch(PATTERNS.get(parts.netloc, ""), parts.path)
    ):
        raise ValueError(
            "Use an HTTPS Cash App, Venmo, PayPal.Me, Ko-fi, Buy Me a Coffee or GitHub Sponsors profile without query parameters."
        )
    return value


def profiles(value):
    """Check every public destination before the caller can offer any link."""
    if (
        type(value) is not dict
        or set(value) not in ({"schema", "url"}, {"schema", "url", "alternatives", "credit"})
        or value["schema"] != CONFIG_SCHEMA
    ):
        raise ValueError("Invalid public support config.")
    url = public_url(value["url"])
    alternatives = value.get("alternatives", [])
    credit = value.get("credit", "")
    if (
        type(alternatives) is not list
        or len(alternatives) > 2
        or any(not public_url(v) or v == url for v in alternatives)
        or len(set(alternatives)) != len(alternatives)
    ):
        raise ValueError("Invalid alternative support links.")
    if type(credit) is not str or (credit and not re.fullmatch(r"@[A-Za-z0-9_]{1,15}", credit)):
        raise ValueError("Use a public X handle for creator credit.")
    if not url and alternatives:
        raise ValueError("A primary support profile is required.")
    return dict(url=url, alternatives=list(alternatives), credit=credit)
