"""Format validation for newly submitted visit identifiers."""

import re

from django.core.exceptions import ValidationError
from django.utils.translation import gettext as _

from shift_manager.queue.models import VisitDetails

DocumentType = VisitDetails.DocumentType
DNI_LETTERS = "TRWAGMYFPDXBNJZSQVHLCKE"
NIE_PREFIXES = {"X": "0", "Y": "1", "Z": "2"}
COMPANY_LETTERS = "JABCDEFGHI"
FOREIGN_DOCUMENT_TYPES = (DocumentType.PASSPORT, DocumentType.FOREIGN_ID, DocumentType.OTHER)
PHONE_TEXT = re.compile(r"\+?[0-9 ().-]+")
DOCUMENT_SEPARATOR_CHARACTERS = " ./’'-"


def visible_document_types(hidden):
    if {"document_type", "document_number"}.intersection(hidden):
        return set()
    allowed = set(DocumentType.values)
    if "customer_type" in hidden:
        allowed.remove(DocumentType.CIF)
    return allowed


def normalize_phone(value):
    """Preserve national numbers and normalize international + and 00 prefixes."""
    if not value:
        return ""
    if not PHONE_TEXT.fullmatch(value):
        raise ValidationError(_("Enter a valid telephone number."))
    digits = "".join(char for char in value if char.isdecimal())
    international = value.startswith("+") or digits.startswith("00")
    if not value.startswith("+") and digits.startswith("00"):
        digits = digits[2:]
    if (
        not 7 <= len(digits) <= 15
        or not any(char != "0" for char in digits)
        or (international and digits.startswith("0"))
    ):
        raise ValidationError(_("Enter a valid telephone number."))
    return f"+{digits}" if international else digits


def phone_search_fragments(value):
    """Match formatted fragments without imposing a complete number's length."""
    if not PHONE_TEXT.fullmatch(value):
        return ()
    digits = "".join(char for char in value if char.isdecimal())
    if len(digits) < 2:
        return ()
    if value.startswith("+"):
        return ("+" + digits,)
    if digits.startswith("00") and len(digits) >= 4:
        # The leading zeros can be part of a substring or an international prefix.
        return (digits, "+" + digits[2:])
    return (digits,)


def _spanish_personal_identifier(kind, value):
    if kind == DocumentType.DNI and re.fullmatch(r"[0-9]{8}[A-Z]", value):
        digits = value[:-1]
    elif kind == DocumentType.NIE and re.fullmatch(r"(?:[XYZ][0-9]{7}|X[0-9]{8})[A-Z]", value):
        # Both the current NIE and the still-valid earlier X format use the control letter.
        digits = NIE_PREFIXES[value[0]] + value[1:-1]
    else:
        return False
    return value[-1] == DNI_LETTERS[int(digits) % 23]


def _spanish_company_identifier(value):
    if not re.fullmatch(r"[ABCDEFGHJNPQRSUVW][0-9]{7}[0-9A-J]", value):
        return False
    digits = [int(char) for char in value[1:-1]]
    doubled = [2 * digit for digit in digits[::2]]
    total = sum(digits[1::2]) + sum(value // 10 + value % 10 for value in doubled)
    control = (-total) % 10
    key, supplied = value[0], value[-1]
    expected = COMPANY_LETTERS[control] if key in "NPQRSW" else str(control)
    return supplied == expected


def _document_alphanumeric(char):
    # Match the alphabetic and decimal characters used by the agenda SQL filter.
    return char.isalpha() or char.isdecimal()


def normalize_document(kind, value):
    if kind in FOREIGN_DOCUMENT_TYPES:
        if (
            2 <= len(value) <= 40
            and _document_alphanumeric(value[0])
            and _document_alphanumeric(value[-1])
            and all(
                _document_alphanumeric(char) or char in DOCUMENT_SEPARATOR_CHARACTERS
                for char in value
            )
        ):
            return value
    elif value.isascii():
        value = value.upper()
        if kind == DocumentType.CIF and _spanish_company_identifier(value):
            return value
        if _spanish_personal_identifier(kind, value):
            return value
    raise ValidationError(_("Enter a valid number for the selected document type."))
