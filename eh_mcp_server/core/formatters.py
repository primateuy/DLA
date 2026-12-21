"""Record formatting for LLM consumption.

Two jobs:
1. smart_default_fields: pick the most useful fields when a caller omits them,
   using a scoring model on par with the competitor's, so text quality matches.
2. record_to_text: a compact hierarchical rendering used by resource reads,
   with timezone-correct datetimes (the competitor hardcodes +00:00; we honor
   the key user's timezone).
"""

from datetime import date, datetime

import pytz

_ESSENTIAL = {"id", "name", "display_name", "active"}
_EXCLUDE_NAMES = {
    "write_date", "create_date", "write_uid", "create_uid", "__last_update",
    "access_token", "access_url", "access_warning",
}
_EXCLUDE_PREFIXES = ("message_", "activity_", "website_message_")
_ZERO_TYPES = {"binary", "image", "html", "one2many", "many2many"}
_TYPE_SCORE = {
    "char": 200, "boolean": 180, "selection": 170, "integer": 160, "float": 160,
    "date": 150, "datetime": 150, "monetary": 140, "many2one": 120, "text": 80,
}
_BUSINESS = (
    "state", "status", "stage", "priority", "company", "currency", "amount",
    "total", "date", "user", "partner", "email", "phone", "street", "city",
    "country", "code", "ref", "number",
)
_MAX_FIELD_LEN = 2000


def _score(name, meta):
    if name in _EXCLUDE_NAMES or name.startswith("_") or name.startswith(_EXCLUDE_PREFIXES):
        return 0
    ftype = meta.get("type")
    if ftype in _ZERO_TYPES:
        return 0
    if name in _ESSENTIAL:
        return 1000
    score = _TYPE_SCORE.get(ftype, 50)
    if meta.get("required"):
        score += 500
    if meta.get("store"):
        score += 200
    else:
        score = min(score, 30)  # non-stored computed fields are capped
    if meta.get("searchable"):
        score += 40
    if any(tok in name for tok in _BUSINESS):
        score += 60
    return score


def smart_default_fields(env, model_name, cap=15):
    """Return up to `cap` high-value field names for a model."""
    try:
        fg = env[model_name].fields_get()
    except Exception:
        return ["display_name"]
    scored = [(name, _score(name, meta)) for name, meta in fg.items()]
    scored = [(n, s) for n, s in scored if s > 0]
    scored.sort(key=lambda x: (-x[1], x[0]))
    names = [n for n, _s in scored[:cap]]
    return names or ["display_name"]


def safe_read(record, fields):
    """Read a single record, never hard-failing on one bad field.

    A blind read of a field the user cannot access (or a broken computed field)
    raises AccessError for the whole read. We try the batch read first, then fall
    back to reading field by field and dropping the ones that raise, so the
    caller always gets whatever is legitimately readable.
    """
    record.ensure_one()
    cr = record.env.cr
    # Each read is wrapped in a savepoint so a DB-level failure (broken computed
    # field, bad ir.rule SQL) rolls back only that statement and never leaves the
    # request cursor in a failed-transaction state.
    try:
        with cr.savepoint():
            return record.read(fields)[0]
    except Exception:
        pass
    data = {"id": record.id}
    for name in fields:
        try:
            with cr.savepoint():
                data[name] = record.read([name])[0].get(name)
        except Exception:
            continue
    return data


def _to_user_tz(env, value):
    """Convert an Odoo datetime (naive UTC or string) to the user's tz, ISO 8601."""
    if isinstance(value, str):
        try:
            value = datetime.strptime(value, "%Y-%m-%d %H:%M:%S")
        except ValueError:
            return value
    if isinstance(value, datetime):
        tzname = env.user.tz or "UTC"
        try:
            tz = pytz.timezone(tzname)
        except Exception:
            tz = pytz.UTC
        aware = pytz.UTC.localize(value) if value.tzinfo is None else value
        return aware.astimezone(tz).isoformat()
    return value


def format_value(env, value, meta):
    ftype = meta.get("type")
    if value is False or value is None:
        return "" if ftype in ("char", "text", "html") else None
    if ftype in ("binary", "image"):
        return "[binary omitted]"
    if ftype == "datetime":
        return _to_user_tz(env, value)
    if ftype == "date":
        return value.isoformat() if isinstance(value, date) else value
    if ftype == "boolean":
        return "Yes" if value else "No"
    if ftype == "monetary":
        try:
            return "{:,.2f}".format(value)
        except (TypeError, ValueError):
            return value
    if ftype == "integer":
        try:
            return "{:,}".format(value)
        except (TypeError, ValueError):
            return value
    if ftype == "selection":
        sel = dict(meta.get("selection") or [])
        return "%s (%s)" % (sel.get(value, value), value)
    if ftype == "many2one" and isinstance(value, (list, tuple)) and len(value) == 2:
        rel = meta.get("relation")
        return "%s (odoo://%s/record/%s)" % (value[1], rel, value[0])
    if ftype in ("one2many", "many2many") and isinstance(value, (list, tuple)):
        return "%d record(s)" % len(value)
    text = str(value)
    if len(text) > _MAX_FIELD_LEN:
        text = text[:_MAX_FIELD_LEN] + "... [truncated, %d chars total]" % len(text)
    return text


def record_to_text(env, model_name, values):
    """Hierarchical text for a single record dict (from read())."""
    fg = env[model_name].fields_get()
    rid = values.get("id")
    name = values.get("display_name") or values.get("name") or ("Record %s" % rid)
    lines = ["=" * 40, "Record: %s/%s" % (model_name, rid), "Name: %s" % name, "=" * 40]
    simple, relation = [], []
    for key, val in values.items():
        if key in ("id",):
            continue
        meta = fg.get(key, {"type": "char"})
        formatted = format_value(env, val, meta)
        if formatted in (None, ""):
            continue
        line = "  %s: %s" % (key, formatted)
        (relation if meta.get("type") in ("many2one", "one2many", "many2many") else simple).append(line)
    lines.extend(simple)
    if relation:
        lines.append("  --- relations ---")
        lines.extend(relation)
    return "\n".join(lines)
