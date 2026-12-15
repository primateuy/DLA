"""Error sanitizer: strip internals from error text before it reaches the client.

Matches (and formalizes) the competitor's must-not-leak guarantee: no file
paths, line numbers, module or class names, memory addresses, tracebacks, SQL
constraint names, or row values escape. Common Odoo faults are mapped to short,
safe messages so the model can act on them.
"""

import re

# Order matters: reduce a traceback to its final line first, then map, then scrub.
_STRIP_PATTERNS = [
    (re.compile(r'File "[^"]+\.py"'), "file"),
    (re.compile(r",?\s*line\s+\d+"), ""),
    (re.compile(r"<class '[^']+'>"), "value"),
    (re.compile(r"\s+at\s+0x[0-9a-fA-F]+"), ""),
    (re.compile(r"\b(?:odoo|psycopg2|werkzeug|mcp_server_odoo|eh_mcp_server)\.[A-Za-z0-9_.]+")," "),
    (re.compile(r"\s{2,}"), " "),
]

# Anything matching this in the final scrubbed text means we could still be
# leaking internals, so we fall back to a generic message.
_SUSPICIOUS = re.compile(
    r'(relation\s+"|constraint|DETAIL:|Failing row|psycopg2|IntegrityError|'
    r'\bSELECT\b|\bINSERT\b|\bUPDATE\b|0x[0-9a-fA-F]{6,}|\.py"|File ")', re.I)

# Friendly mappings for common Odoo faults. First match wins.
_MAPPINGS = [
    (re.compile(r"violates check constraint", re.I), "A value did not pass a validation rule."),
    (re.compile(r"Invalid field '?([\w.]+)'?", re.I), "Invalid field '%s' in the request."),
    (re.compile(r"(?:Model|object) '?([\w.]+)'? (?:does not exist|not found)", re.I),
     "Model '%s' is not available."),
    (re.compile(r"duplicate key|unique constraint", re.I),
     "A record with these values already exists."),
    (re.compile(r"foreign key|still referenced", re.I),
     "This record is referenced by other records and cannot be changed."),
    (re.compile(r"not[- ]null|null value in column", re.I), "A required value is missing."),
    (re.compile(r"Connection refused|could not connect", re.I),
     "Cannot reach the Odoo server."),
    (re.compile(r"timeout|timed out", re.I), "The request timed out."),
    (re.compile(r"Access ?Denied|not allowed|AccessError", re.I),
     "Access denied for this operation."),
    (re.compile(r"MissingError|Record does not exist|does not seem to exist", re.I),
     "The requested record was not found."),
    (re.compile(r"Invalid|malformed domain", re.I), "The search criteria are invalid."),
]


_GENERIC = "The operation could not be completed."


def _final_line(message):
    """Keep only the final, non-empty line. Multi-line DB/psycopg2 errors put
    table names and row values on their own lines (DETAIL: Failing row ...), so
    we never join multiple lines."""
    lines = [ln for ln in str(message).splitlines() if ln.strip()]
    return lines[-1] if lines else str(message)


def _clean_token(token):
    """A captured identifier may be a dotted module/model path; keep the last
    segment only and bound its length so nothing internal is echoed."""
    return str(token).split(".")[-1][:64]


def sanitize(message):
    text = _final_line(message)
    for pattern, template in _MAPPINGS:
        m = pattern.search(text)
        if m:
            try:
                return (template % _clean_token(m.group(1))) if m.groups() else template
            except (IndexError, TypeError):
                return template
    # No friendly mapping: scrub, then if anything internal still survives, use
    # a generic message rather than risk a leak (whitelist posture).
    for pattern, repl in _STRIP_PATTERNS:
        text = pattern.sub(repl, text)
    text = text.strip()
    if len(text) < 5 or _SUSPICIOUS.search(text):
        return _GENERIC
    return text[0].upper() + text[1:]
