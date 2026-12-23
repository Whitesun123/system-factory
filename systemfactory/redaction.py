"""Secret redaction shared by the store (events, errors), the API, the CLI and evidence exports.

Two modes (review of M2.1):
- prose (logs, errors, titles, events, notes): a value after a secret-named field is withheld up to the end of the
  line, so a passphrase with spaces does not leak;
- code (diffs, evidence content, test output, model replies): only recognisable secret shapes, quoted literals under
  secret names and `NAME=value` environment lines are withheld. Expressions are never hidden, so a human approving a
  change sees exactly the logic it contains.

Every quantifier is bounded: the patterns stay linear on adversarial output (no catastrophic backtracking).
Kept free of provider and HTTP imports so the persistence layer can use it."""
from __future__ import annotations

import re
from typing import Any

# The secret word, optionally with a short prefix (DB_, client, GITHUB_, ...; camelCase too) and the suffixes that
# common names carry (SECRET_KEY_BASE, PASSWORD_1). The prefix is lazy and bounded: linear matching.
_CORE = (r"(?:authorization|api[-_]?key|apikey|access[-_]?token|auth[-_]?token|refresh[-_]?token|token|"
         r"secret(?:[-_]?key)?(?:[-_]?base)?|access[-_]?key|private[-_]?key|password(?:[-_]?\d{1,3})?|passwd|"
         r"passphrase|credentials?)")
_NAME = r"(?<![A-Za-z0-9_-])[A-Za-z0-9_-]{0,40}?" + _CORE
_SEP = r"\s{0,10}(?::|=(?!=))\s{0,10}"  # `:` or a single `=`; never `==`, `!=`, `<=`, `>=`
_QUOTED = r"""(?:"(?:[^"\\\n]|\\.){0,2000}"|'(?:[^'\\\n]|\\.){0,2000}')"""

_SHAPES = [
    # to its END line, or to the end of the text when it was cut off. One pattern: the scan happens once (linear).
    (re.compile(r"-----BEGIN [A-Z ]{0,40}PRIVATE KEY-----(?:[\s\S]*?-----END [A-Z ]{0,40}PRIVATE KEY-----|[\s\S]*)"),
     "<redacted:private-key>"),
    (re.compile(r"sk-ant-[A-Za-z0-9_-]{10,}"), "<redacted:anthropic-key>"),
    (re.compile(r"sk-[A-Za-z0-9_-]{20,}"), "<redacted:api-key>"),
    (re.compile(r"github_pat_[A-Za-z0-9_]{20,}"), "<redacted:github-token>"),
    (re.compile(r"gh[pousr]_[A-Za-z0-9]{20,}"), "<redacted:github-token>"),
    (re.compile(r"xox[abeoprs]-[A-Za-z0-9-]{10,}"), "<redacted:slack-token>"),
    (re.compile(r"AKIA[0-9A-Z]{16}"), "<redacted:aws-key>"),
    # credentials inside a URL authority (user:password@, token@, :password@, an @ inside the password)
    (re.compile(r"(?i)(?<![a-z0-9+.-])([a-z][a-z0-9+.-]{0,31}://)[^\s/?#]{1,512}@"), r"\1<redacted>@"),
    (re.compile(r"(?i)\bbearer\s{1,10}[A-Za-z0-9._~+/=-]{12,}"), "Bearer <redacted>"),
]
_QUOTED_FIELD = re.compile(r"""(?i)(["']?)(""" + _NAME + r""")\1(""" + _SEP + r""")""" + _QUOTED)
_PROSE_FIELD = re.compile(r"""(?i)(["']?)(""" + _NAME + r""")\1(""" + _SEP + r""")(?:(?:bearer|basic|token)\s{1,10})?"""
                          r"""[^\s"',;}][^\n"',;}]{0,500}""")
_ENV_LINE = re.compile(r"""(?im)^([+\- ]?[ \t]{0,40}(?:export[ \t]{1,10})?""" + _NAME + r"""=)[^\s"'=][^\s]{0,500}[ \t]*$""")

# A field with one of these names holds a secret whatever its value looks like (review M4).
_SECRET_FIELD = re.compile(r"(?i)^[A-Za-z0-9_-]{0,40}?" + _CORE + r"$")
# Fields whose text is code or program output: redacted in code mode, never by rewriting expressions.
CODE_FIELDS = frozenset({"content", "diff", "patch", "output", "output_tail", "probe", "source", "response",
                         "body", "stdout", "stderr"})


def redact(text: str, *, code: bool = False) -> str:
    for rx, rep in _SHAPES:
        text = rx.sub(rep, text)
    text = _QUOTED_FIELD.sub(r"\1\2\1\3<redacted>", text)
    if code:
        return _ENV_LINE.sub(r"\1<redacted>", text)
    return _PROSE_FIELD.sub(r"\1\2\1\3<redacted>", text)


def redact_code(text: str) -> str:
    return redact(text, code=True)


def secret_field(name: object) -> bool:
    return isinstance(name, str) and bool(_SECRET_FIELD.match(name.strip()))


def redact_obj(obj: Any, *, code: bool = False) -> Any:
    """`redact` applied to every string in a JSON-like value, keys included (a key can be a URL with credentials);
    values under secret-named fields are replaced whole, and code-bearing fields are redacted in code mode."""
    if isinstance(obj, str):
        return redact(obj, code=code)
    if isinstance(obj, dict):
        return {(redact(k) if isinstance(k, str) else k):
                ("<redacted>" if secret_field(k) and v not in (None, "")
                 else redact_obj(v, code=code or k in CODE_FIELDS)) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [redact_obj(v, code=code) for v in obj]
    return obj


def safe(obj: Any) -> Any:
    """The shared safe projection for presentation (CLI, API, logs, exports): stored originals stay byte-exact for
    verification, everything shown is passed through here."""
    return redact_obj(obj)
