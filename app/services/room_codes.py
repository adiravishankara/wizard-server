"""Memorable hyphenated room codes (e.g. brave-otter-lamp).

Uses the EFF short wordlist via ``xkcdpass`` — short, common, family-friendly
words designed for human typing. Codes are lowercase and hyphen-separated.
"""
from __future__ import annotations

import re
from typing import Iterable, Optional, Set

from xkcdpass import xkcd_password as xp

# EFF short words are 3–5 letters; three words + hyphens stay easy to type/say.
_NUM_WORDS = 3
_MAX_ATTEMPTS = 64
_WORDFILE = xp.locate_wordfile("eff-short")
_WORDLIST = xp.generate_wordlist(
    wordfile=_WORDFILE,
    min_length=3,
    max_length=6,
)

# Letter words separated by single hyphens (after normalization).
_CODE_RE = re.compile(r"^[a-z]+(?:-[a-z]+){1,2}$")


def normalize_room_code(raw: Optional[str]) -> str:
    """Forgiving normalize: trim, lower case, spaces/underscores → hyphens."""
    if raw is None:
        return ""
    s = str(raw).strip().lower()
    s = s.replace("_", "-")
    s = re.sub(r"\s+", "-", s)
    s = re.sub(r"-{2,}", "-", s)
    return s.strip("-")


def is_valid_room_code(code: str) -> bool:
    """True if ``code`` is already normalized and looks like a 2–3 word slug."""
    return bool(code) and _CODE_RE.match(code) is not None


def generate_room_code() -> str:
    """One random 3-word hyphenated slug from the EFF short list."""
    return xp.generate_xkcdpassword(
        _WORDLIST,
        numwords=_NUM_WORDS,
        delimiter="-",
    ).lower()


def allocate_room_code(taken: Iterable[str], *, attempts: int = _MAX_ATTEMPTS) -> str:
    """Return a code not present in ``taken`` (active room ids)."""
    occupied: Set[str] = {normalize_room_code(x) for x in taken if x}
    for _ in range(attempts):
        code = generate_room_code()
        if code not in occupied:
            return code
    raise RuntimeError("Could not allocate a unique room code")
