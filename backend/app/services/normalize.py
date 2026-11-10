"""Text normalization and similarity helpers used for record matching.

Everything here is deterministic and uses only the standard library.
"""

from __future__ import annotations

import re
import unicodedata
from difflib import SequenceMatcher

_LEGAL_SUFFIXES = {
    "ltd", "limited", "inc", "incorporated", "llc", "llp", "corp", "corporation",
    "co", "company", "plc", "gmbh", "pvt", "private", "pte", "sa", "ag",
}

_UNIT_SYNONYMS = {
    "inch": "in", "inches": "in",
    "pack": "pk", "packs": "pk", "pkt": "pk",
    "box": "bx", "boxes": "bx",
    "pieces": "pc", "piece": "pc", "pcs": "pc",
    "metre": "m", "meter": "m", "metres": "m", "meters": "m",
    "litre": "l", "liter": "l", "litres": "l", "liters": "l",
    "black": "blk", "white": "wht",
    "wireless": "wl",
}

_STOPWORDS = {"the", "a", "an", "of", "for", "with", "and", "x"}


def _ascii_fold(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def normalize_identifier(raw: str | None) -> str:
    """Canonical form of a document identifier.

    ``PO-000123``, ``po 123`` and ``P.O.#000123`` all become ``PO123``.
    """
    if not raw:
        return ""
    text = re.sub(r"[^A-Z0-9]", "", _ascii_fold(raw).upper())
    return re.sub(r"(?<![0-9])0+(?=[0-9])", "", text)


def normalize_vendor_name(raw: str | None) -> str:
    """Lower-case a vendor name and drop punctuation and legal suffixes."""
    if not raw:
        return ""
    text = _ascii_fold(raw).lower().replace("&", " and ")
    tokens = re.findall(r"[a-z0-9]+", text)
    kept = [t for t in tokens if t not in _LEGAL_SUFFIXES and t != "and"]
    return " ".join(kept or tokens)


def description_tokens(raw: str | None) -> list[str]:
    if not raw:
        return []
    text = _ascii_fold(raw).lower().replace('"', " in ")
    # Split letters from digits so that "24in" and "24-inch" tokenize alike.
    text = re.sub(r"(?<=[0-9])(?=[a-z])|(?<=[a-z])(?=[0-9])", " ", text)
    tokens = [_UNIT_SYNONYMS.get(t, t) for t in re.findall(r"[a-z0-9]+", text)]
    return [t for t in tokens if t not in _STOPWORDS]


def similarity(a: str, b: str) -> float:
    """Character-level similarity between two already-normalized strings."""
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    return SequenceMatcher(None, a, b, autojunk=False).ratio()


def description_similarity(a: str | None, b: str | None) -> float:
    """Order-insensitive similarity between two item descriptions (0 to 1)."""
    ta, tb = description_tokens(a), description_tokens(b)
    if not ta or not tb:
        return 0.0
    sa, sb = set(ta), set(tb)
    jaccard = len(sa & sb) / len(sa | sb)
    ordered = similarity(" ".join(sorted(ta)), " ".join(sorted(tb)))
    return max(jaccard, ordered)
