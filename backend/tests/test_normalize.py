import pytest

from app.services.normalize import (
    description_similarity,
    normalize_identifier,
    normalize_vendor_name,
)


@pytest.mark.parametrize("raw", ["PO-000123", "po 123", "P.O.#000123", "PO000123"])
def test_identifier_variants_normalize_alike(raw):
    assert normalize_identifier(raw) == "PO123"


def test_identifier_keeps_significant_zeros():
    assert normalize_identifier("PO-100") == "PO100"
    assert normalize_identifier("PO-0") == "PO0"
    assert normalize_identifier(None) == ""


@pytest.mark.parametrize(
    "raw",
    ["Acme Supply Ltd", "ACME SUPPLY LIMITED", "Acme Supply, Ltd.", "acme supply"],
)
def test_vendor_formatting_variants_normalize_alike(raw):
    assert normalize_vendor_name(raw) == "acme supply"


def test_vendor_ampersand_and_accents():
    assert normalize_vendor_name("Print & Label Co") == normalize_vendor_name("Print and Label")
    assert normalize_vendor_name("Café Müller GmbH") == "cafe muller"


def test_vendor_name_made_only_of_suffix_words_is_kept():
    assert normalize_vendor_name("The Company Inc") != ""
    assert normalize_vendor_name("Company Ltd") != ""


def test_description_similarity():
    assert description_similarity("Dell 24in Monitor", "Monitor, 24-inch Dell") == 1.0
    assert description_similarity("Dell 24in Monitor", "Ergonomic Office Chair") < 0.5
    assert description_similarity("", "Monitor") == 0.0
