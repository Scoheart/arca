"""Encode Codex mobile pairing locally. Treat both the link and QR as secrets."""

import re
import time
from urllib.parse import parse_qsl, quote, urlencode, urlsplit

import qrcode
from qrcode.exceptions import DataOverflowError

PAIR_URL = "https://chatgpt.com/codex/pair"
INVALID = "Invalid Codex pairing response"


def pairing_url(code: str) -> str:
    if (
        not isinstance(code, str)
        or not code.strip()
        or re.search(r"[\x00-\x1f\x7f]", code)
    ):
        raise ValueError(INVALID)
    try:
        if re.match(r"^[a-z][a-z0-9+.-]*://", code, re.I) or code.lower().startswith(
            ("http:", "https:")
        ):
            # Preserve a prebuilt link only for the exact mobile pairing route.
            url = urlsplit(code)
            fields = parse_qsl(
                url.query, keep_blank_values=True, strict_parsing=True, errors="strict"
            )
            if (
                url.scheme != "https"
                or url.netloc.lower() != "chatgpt.com"
                or url.path != "/codex/pair"
                or "#" in code
                or re.search(r"\s|%(?![0-9a-fA-F]{2})", code)
                or len(fields) != 1
                or fields[0][0] != "pairing_code"
                or not fields[0][1].strip()
                or re.search(r"[\x00-\x1f\x7f]", fields[0][1])
            ):
                raise ValueError(INVALID)
            return code
        # Opaque codes can contain literal '+', '/', '=' and percent sequences.
        return PAIR_URL + "?" + urlencode({"pairing_code": code}, quote_via=quote)
    except ValueError:
        # URL parsing errors can include the input.
        raise ValueError(INVALID) from None


def pairing_qr(pair: dict) -> qrcode.QRCode:
    expires = pair.get("expiresAt")
    if type(expires) is not int or expires <= time.time():
        raise ValueError("Pairing expired or missing expiry. Request a new code.")
    qr = qrcode.QRCode(border=4)
    qr.add_data(pairing_url(pair.get("pairingCode")))
    try:
        qr.make(fit=True)
    except (ValueError, DataOverflowError):
        raise ValueError(INVALID) from None
    return qr
