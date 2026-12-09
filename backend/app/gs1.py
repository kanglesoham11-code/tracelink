"""GS1 identifier construction and validation.

Sentinel only ever handles three identifier families:

    SGTIN  urn:epc:id:sgtin:{companyPrefix}.{itemRef}.{serial}
    SSCC   urn:epc:id:sscc:{companyPrefix}.{serialRef}
    SGLN   urn:epc:id:sgln:{companyPrefix}.{locationRef}.{ext}

Two digit helpers matter here: GTIN-14 check digit computation and strict
component validation. A malformed identifier is a data-quality defect, so the
validators are intentionally unforgiving.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

SGTIN_RE = re.compile(r"^urn:epc:id:sgtin:(\d{6})\.(\d{7})\.([A-Za-z0-9._~-]{1,20})$")
SSCC_RE = re.compile(r"^urn:epc:id:sscc:(\d{6})\.(\d{11})$")
SGLN_RE = re.compile(r"^urn:epc:id:sgln:(\d{6})\.(\d{5})\.(\d{1,6})$")
GTIN_RE = re.compile(r"^\d{14}$")


class IdentifierError(ValueError):
    """Raised when a GS1 identifier is structurally invalid."""


def gtin_check_digit(body13: str) -> int:
    """GS1 mod-10 check digit over a 13 digit body (weights 3,1 from the right)."""
    if len(body13) != 13 or not body13.isdigit():
        raise IdentifierError("check digit requires exactly 13 digits")
    total = 0
    for index, char in enumerate(reversed(body13)):
        total += int(char) * (3 if index % 2 == 0 else 1)
    return (10 - total % 10) % 10


def make_gtin(company_prefix: str, item_ref: str, indicator: str = "0") -> str:
    """Build a GTIN-14 from a 6 digit prefix and 6 digit item reference."""
    body = f"{indicator}{company_prefix}{item_ref}"
    if len(body) != 13 or not body.isdigit():
        raise IdentifierError("company prefix and item reference must total 12 digits")
    return body + str(gtin_check_digit(body))


def validate_gtin(gtin: str) -> bool:
    if not GTIN_RE.match(gtin):
        return False
    return str(gtin_check_digit(gtin[:13])) == gtin[13]


def make_sgtin(company_prefix: str, item_ref7: str, serial: int | str) -> str:
    return f"urn:epc:id:sgtin:{company_prefix}.{item_ref7}.{serial}"


def make_sscc(company_prefix: str, serial_ref: int | str) -> str:
    return f"urn:epc:id:sscc:{company_prefix}.{int(serial_ref):011d}"


def make_sgln(company_prefix: str, location_ref: str, ext: int | str = 0) -> str:
    return f"urn:epc:id:sgln:{company_prefix}.{location_ref}.{ext}"


@dataclass(frozen=True)
class SGTIN:
    company_prefix: str
    item_ref: str
    serial: str
    raw: str

    @property
    def gtin(self) -> str:
        body = f"{self.company_prefix}{self.item_ref}"
        return body + str(gtin_check_digit(body))

    @property
    def item_ref_digits(self) -> str:
        return self.item_ref[1:]


def parse_sgtin(value: str) -> SGTIN:
    match = SGTIN_RE.match(value or "")
    if not match:
        raise IdentifierError(f"invalid SGTIN: {value!r}")
    prefix, item_ref, serial = match.groups()
    return SGTIN(company_prefix=prefix, item_ref=item_ref, serial=serial, raw=value)


def parse_sscc(value: str) -> tuple[str, str]:
    match = SSCC_RE.match(value or "")
    if not match:
        raise IdentifierError(f"invalid SSCC: {value!r}")
    return match.group(1), match.group(2)


def parse_sgln(value: str) -> tuple[str, str, str]:
    match = SGLN_RE.match(value or "")
    if not match:
        raise IdentifierError(f"invalid SGLN: {value!r}")
    return match.group(1), match.group(2), match.group(3)
