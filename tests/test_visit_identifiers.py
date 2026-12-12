"""Validate formats without requiring an identity or telephone lookup."""

import pytest
from django.core.exceptions import ValidationError

from shift_manager.queue.identifiers import (
    normalize_document,
    normalize_phone,
    phone_search_fragments,
)


@pytest.mark.parametrize(
    ("kind", "raw", "normalized"),
    [
        ("dni", "00000000t", "00000000T"),
        ("nie", "Z0000000m", "Z0000000M"),
        ("nie", "X00000000T", "X00000000T"),
        ("cif", "B00000000", "B00000000"),
        ("cif", "J00000000", "J00000000"),
        ("cif", "W0000000J", "W0000000J"),
        ("cif", "P0000000J", "P0000000J"),
        ("passport", "AB-00.01", "AB-00.01"),
        ("foreign_id", "識別 ０１", "識別 ０１"),
        ("other", "A/01", "A/01"),
    ],
)
def test_admits_supported_document_formats(kind, raw, normalized):
    assert normalize_document(kind, raw) == normalized


@pytest.mark.parametrize(
    ("kind", "raw"),
    [
        ("dni", "00000000A"),
        ("dni", "１２３４５６７８Z"),
        ("nie", "Z0000000A"),
        ("cif", "B0000000J"),
        ("cif", "J0000000J"),
        ("cif", "W00000000"),
        ("cif", "P00000000"),
        ("cif", "B00000001"),
        ("passport", "A"),
        ("passport", "A\n01"),
        ("foreign_id", "A" * 41),
        ("foreign_id", "--"),
        ("other", "A\u200b01"),
    ],
)
def test_rejects_bad_formats_or_control_characters(kind, raw):
    with pytest.raises(ValidationError):
        normalize_document(kind, raw)


@pytest.mark.parametrize(
    ("raw", "normalized"),
    [
        ("", ""),
        ("020 7946 0958", "02079460958"),
        ("+44 (20) 7946-0958", "+442079460958"),
        ("00 1 202 555 0123", "+12025550123"),
        ("+123456789012345", "+123456789012345"),
    ],
)
def test_normalizes_international_numbers_without_assuming_country(raw, normalized):
    assert normalize_phone(raw) == normalized


@pytest.mark.parametrize(
    "raw", ["+000123456", "+1234567890123456", "000000000", "12+3456789", "ABC1234567", "123456"]
)
def test_rejects_invalid_phone_number_syntax(raw):
    with pytest.raises(ValidationError):
        normalize_phone(raw)


@pytest.mark.parametrize(
    ("query", "fragments"),
    [
        ("+44 7700", ("+447700",)),
        ("00 44 77", ("004477", "+4477")),
        ("00 900", ("00900", "+900")),
        ("70 090", ("70090",)),
        ("letters 123", ()),
        ("+4", ()),
    ],
)
def test_phone_search_preserves_both_interpretations_of_leading_zeros(query, fragments):
    assert phone_search_fragments(query) == fragments
