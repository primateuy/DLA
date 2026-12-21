"""Phase 1 read tools: describe_model and aggregate_records.

describe_model gives the client structured field metadata so it can plan calls
without guessing (beats the competitor's plain fields resource). aggregate_records
does server-side grouping, dispatching to formatted_read_group on Odoo 19 and
read_group on older series.
"""

from odoo import release

from . import permissions
from .registry import register, ToolError

_FIELD_ATTRS = ("type", "string", "required", "readonly", "store",
                "relation", "selection", "help")


def normalize_read_group(groups, groupby, aggregates):
    """Reshape Odoo <19 read_group output to the 19 formatted_read_group shape.

    Without this the same aggregate call returns divergent structures across
    Odoo versions. We map __domain -> __extra_domain, drop __context, keep
    __count and the groupby keys, and expose each requested 'field:agg' value
    (read_group returns it under the bare field name).
    """
    # Base field names that appear only as an aggregate source (not as a
    # groupby) must not be copied verbatim: Odoo 19 emits them solely under the
    # 'field:agg' key, so we match that shape.
    gb_fields = {gb.split(":", 1)[0] for gb in groupby}
    base_fields = {a.split(":", 1)[0] for a in aggregates if ":" in a} - gb_fields
    out = []
    for g in groups:
        row = {}
        for key, value in g.items():
            if key == "__domain":
                row["__extra_domain"] = value
            elif key == "__context" or key in base_fields:
                continue
            else:
                row[key] = value
        for agg in aggregates:
            if agg == "__count":
                continue
            if ":" in agg:
                field = agg.split(":", 1)[0]
                if field in g and agg not in row:
                    row[agg] = g[field]
        out.append(row)
    return out


def _clean_domain(domain):
    if domain is None:
        return []
    if not isinstance(domain, list):
        raise ToolError("domain must be a list of Odoo leaves.")
    for leaf in domain:
        if isinstance(leaf, str):
            if leaf not in ("&", "|", "!"):
                raise ToolError("Invalid domain operator: %s" % leaf)
        elif isinstance(leaf, (list, tuple)):
            if len(leaf) != 3:
                raise ToolError("Domain leaf must have 3 elements.")
        else:
            raise ToolError("Invalid domain leaf.")
    return domain


# --- describe_model --------------------------------------------------------

def _describe_model(env, args):
    model = args.get("model")
    if not model or not isinstance(model, str):
        raise ToolError("model is required.")
    permissions.require(env, model, "read")
    pol = permissions.policy(env, model)
    fg = env[model].fields_get()
    allowed = set(pol.mcp_filter_fields(list(fg.keys()), "read")) if pol else None
    fields = []
    for name, meta in fg.items():
        if allowed is not None and name not in allowed:
            continue  # respect the Pro field policy: do not leak masked fields
        entry = {"name": name}
        for attr in _FIELD_ATTRS:
            if attr in meta and meta[attr] not in (None, False, ""):
                entry[attr] = meta[attr]
        fields.append(entry)
    fields.sort(key=lambda f: f["name"])
    return {"structuredContent": {"model": model, "fields": fields, "count": len(fields)}}


register({
    "name": "describe_model",
    "title": "Describe Model",
    "description": "Return structured field metadata (type, label, required, relation) for a model.",
    "inputSchema": {
        "type": "object",
        "properties": {"model": {"type": "string"}},
        "required": ["model"],
        "additionalProperties": False,
    },
    "outputSchema": {
        "type": "object",
        "properties": {
            "model": {"type": "string"},
            "fields": {"type": "array", "items": {"type": "object"}},
            "count": {"type": "integer"},
        },
        "required": ["fields"],
        "additionalProperties": True,
    },
    "annotations": {
        "title": "Describe Model",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    },
    "handler": _describe_model,
})


# --- aggregate_records -----------------------------------------------------

def _aggregate_records(env, args):
    model = args.get("model")
    groupby = args.get("groupby")
    if not model or not isinstance(model, str):
        raise ToolError("model is required.")
    if not isinstance(groupby, list) or not groupby:
        raise ToolError("groupby must be a non-empty list.")
    permissions.require(env, model, "read")
    pol = permissions.policy(env, model)

    # Apply the Pro policy: narrow by the record domain and forbid grouping or
    # aggregating over masked fields (otherwise aggregate would leak values a
    # scoped/field-masked key must not see).
    domain = _clean_domain(args.get("domain")) + (pol.mcp_record_domain("read") if pol else [])
    aggregates = args.get("aggregates") or ["__count"]
    if pol:
        base = {gb.split(":", 1)[0] for gb in groupby if isinstance(gb, str)}
        base |= {a.split(":", 1)[0] for a in aggregates if isinstance(a, str) and ":" in a}
        allowed = set(pol.mcp_filter_fields(list(base), "read"))
        denied = base - allowed
        if denied:
            raise ToolError("Fields not permitted for aggregation: %s" % ", ".join(sorted(denied)))
    order = args.get("order") if isinstance(args.get("order"), str) else None
    offset = args.get("offset") or 0
    limit = args.get("limit") if isinstance(args.get("limit"), int) and args["limit"] > 0 else None

    Model = env[model]
    if release.version_info[0] >= 19 and hasattr(Model, "formatted_read_group"):
        groups = Model.formatted_read_group(
            domain, groupby, aggregates, offset=offset, limit=limit, order=order
        )
    else:
        # Older series: read_group, then normalize to the 19 shape so clients
        # get identical structure on every version.
        fields = [a for a in aggregates if a != "__count"]
        raw = Model.read_group(
            domain, fields, groupby, offset=offset, limit=limit, orderby=order, lazy=False
        )
        groups = normalize_read_group(raw, groupby, aggregates)
    return {"structuredContent": {
        "groups": groups,
        "model": model,
        "groupby": groupby,
        "aggregates": aggregates,
    }}


register({
    "name": "aggregate_records",
    "title": "Aggregate Records",
    "description": "Group and aggregate records server-side (counts, sums, averages).",
    "inputSchema": {
        "type": "object",
        "properties": {
            "model": {"type": "string"},
            "groupby": {"type": "array", "items": {"type": "string"}},
            "aggregates": {"type": "array", "items": {"type": "string"},
                           "description": "e.g. ['amount_total:sum']; defaults to ['__count']."},
            "domain": {"type": "array", "items": {}},
            "order": {"type": "string"},
            "limit": {"type": "integer", "minimum": 1},
            "offset": {"type": "integer", "minimum": 0},
        },
        "required": ["model", "groupby"],
        "additionalProperties": False,
    },
    "outputSchema": {
        "type": "object",
        "properties": {
            "groups": {"type": "array", "items": {"type": "object"}},
            "model": {"type": "string"},
        },
        "required": ["groups"],
        "additionalProperties": True,
    },
    "annotations": {
        "title": "Aggregate Records",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    },
    "handler": _aggregate_records,
})
