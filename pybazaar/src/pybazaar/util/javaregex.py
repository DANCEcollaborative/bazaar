"""Compile Java-flavoured regexes from agent files (dictionaries, scenarios) with Python's ``re``.

The two dialects mostly agree. This translates the Java-only POSIX classes
(``\\p{Punct}``, ``\\p{Alpha}``, ...) into Python character classes; anything
else is passed through unchanged.
"""

from __future__ import annotations

import re

_PUNCT = r"!-/:-@\[-`{-~"
_CLASSES = {
    "Punct": _PUNCT,
    "Alpha": "a-zA-Z",
    "Digit": "0-9",
    "Alnum": "a-zA-Z0-9",
    "Upper": "A-Z",
    "Lower": "a-z",
    "Space": r" \t\n\x0b\f\r",
    "XDigit": "0-9a-fA-F",
    "Graph": "!-~",
    "Print": " -~",
    "Blank": r" \t",
    "Cntrl": r"\x00-\x1f\x7f",
    "ASCII": r"\x00-\x7f",
}
_POSIX = re.compile(r"\\([pP])\{(\w+)\}")


def translate(pattern: str) -> str:
    def sub(m: re.Match) -> str:
        body = _CLASSES.get(m.group(2))
        if body is None:
            return m.group(0)
        return f"[{'^' if m.group(1) == 'P' else ''}{body}]"

    # Note: a \p{..} written inside [...] would need different handling; none of the agent files do that.
    return _POSIX.sub(sub, pattern)


def compile_java(pattern: str, flags: int = 0) -> re.Pattern:
    return re.compile(translate(pattern), flags)
