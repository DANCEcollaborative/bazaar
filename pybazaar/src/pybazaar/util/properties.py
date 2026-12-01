"""Reader for Java ``.properties`` files.

Agent ``runtime/properties/*.properties`` files are shared between the Java and
Python implementations, so this follows ``java.util.Properties.load`` closely:
``key=value``, ``key:value`` and ``key value`` separators, ``#``/``!`` comments,
backslash line continuations (leading whitespace on the continued line is
dropped), and the usual escapes (``\\n``, ``\\t``, ``\\uXXXX``, ``\\=`` ...).
"""

from __future__ import annotations

from pathlib import Path
from typing import Iterator, Optional

_ESCAPES = {"t": "\t", "n": "\n", "r": "\r", "f": "\f"}


class Properties(dict):
    """A ``dict[str, str]`` with Java-style ``get_property`` accessors."""

    def get_property(self, key: str, default: Optional[str] = None) -> Optional[str]:
        return self.get(key, default)

    def get_bool(self, key: str, default: bool = False) -> bool:
        value = self.get(key)
        if value is None:
            return default
        # Boolean.parseBoolean: only "true" (any case) is true.
        return value.strip().lower() == "true"

    def get_int(self, key: str, default: int = 0) -> int:
        try:
            return int(self[key].strip())
        except (KeyError, ValueError):
            return default

    def get_float(self, key: str, default: float = 0.0) -> float:
        try:
            return float(self[key].strip())
        except (KeyError, ValueError):
            return default


def _logical_lines(text: str) -> Iterator[str]:
    pending = ""
    for raw in text.splitlines():
        line = raw.lstrip(" \t\f")
        if not pending and (not line or line[0] in "#!"):
            continue
        # A line ending in an odd number of backslashes continues.
        stripped = line
        trailing = len(stripped) - len(stripped.rstrip("\\"))
        if trailing % 2 == 1:
            pending += stripped[:-1]
            continue
        yield pending + stripped
        pending = ""
    if pending:
        yield pending


def _unescape(s: str) -> str:
    out = []
    i = 0
    while i < len(s):
        c = s[i]
        if c == "\\" and i + 1 < len(s):
            n = s[i + 1]
            if n == "u" and i + 6 <= len(s):
                try:
                    out.append(chr(int(s[i + 2 : i + 6], 16)))
                    i += 6
                    continue
                except ValueError:
                    pass
            out.append(_ESCAPES.get(n, n))
            i += 2
            continue
        out.append(c)
        i += 1
    return "".join(out)


def _split_key_value(line: str) -> tuple[str, str]:
    i = 0
    n = len(line)
    while i < n:
        c = line[i]
        if c == "\\":
            i += 2
            continue
        if c in "=: \t\f":
            break
        i += 1
    key = line[:i]
    rest = line[i:]
    # Skip whitespace, then at most one '=' or ':', then whitespace again.
    rest = rest.lstrip(" \t\f")
    if rest[:1] in ("=", ":"):
        rest = rest[1:].lstrip(" \t\f")
    return _unescape(key), _unescape(rest)


def parse_properties(text: str) -> Properties:
    props = Properties()
    for line in _logical_lines(text):
        key, value = _split_key_value(line)
        props[key] = value
    return props


def find_properties_file(name: Optional[str]) -> Optional[Path]:
    """Resolve a properties file the way Basilica does: as given, then under ``properties/``."""
    if not name or not name.strip():
        return None
    p = Path(name)
    if p.exists():
        return p
    p = Path("properties") / name
    if p.exists():
        return p
    return None


def load_properties(name: Optional[str]) -> Properties:
    """Load a properties file (or an empty ``Properties`` if it does not exist)."""
    path = find_properties_file(name)
    if path is None:
        return Properties()
    return parse_properties(path.read_text(encoding="utf-8", errors="replace"))
