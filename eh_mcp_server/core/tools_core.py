"""Phase 0 read tools: who_am_i, list_models, search_records, get_record.

Each tool declares a real inputSchema and outputSchema and returns
structuredContent. Handlers run in an environment bound to the API key's user,
so Odoo ACLs and record rules apply on top of the MCP permission gate.
"""

from . import permissions, formatters
from .registry import register, ToolError

_NO_ARGS = {"type": "object", "properties": {}, "additionalProperties": False}


def _default_limit(env):
    try:
        return int(env["ir.config_parameter"].sudo().get_param("eh_mcp.default_limit", "10"))
    except (TypeError, ValueError):
        return 10


def _max_limit(env):
    try:
        return int(env["ir.config_parameter"].sudo().get_param("eh_mcp.max_limit", "100"))
    except (TypeError, ValueError):
        return 100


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


def _clean_fields(fields):
    if not fields:
        return ["display_name"]
    if not isinstance(fields, list):
        raise ToolError("fields must be a list of field names.")
    out = [f for f in fields if isinstance(f, str) and not f.startswith("_")]
    return out or ["display_name"]


# --- who_am_i --------------------------------------------------------------

def _who_am_i(env, args):
    user = env.user
    enabled = env["mcp.enabled.model"].sudo().search_count([("active", "=", True)])
    data = {
        "user_id": user.id,
        "login": user.login,
        "name": user.name,
        "company": user.company_id.name,
        "lang": user.lang,
        "tz": user.tz or "UTC",
        "mcp_enabled": permissions.is_mcp_enabled(env),
        "enabled_models": enabled,
    }
    return {"structuredContent": data}


register({
    "name": "who_am_i",
    "title": "Who Am I",
    "description": "Return the authenticated user, company, and MCP context for this key.",
    "inputSchema": _NO_ARGS,
    "outputSchema": {
        "type": "object",
        "properties": {
            "user_id": {"type": "integer"},
            "login": {"type": "string"},
            "name": {"type": "string"},
            "company": {"type": "string"},
            "lang": {"type": "string"},
            "tz": {"type": "string"},
            "mcp_enabled": {"type": "boolean"},
            "enabled_models": {"type": "integer"},
        },
        "required": ["user_id", "login"],
        "additionalProperties": True,
    },
    "annotations": {
        "title": "Who Am I",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    },
    "handler": _who_am_i,
})


# --- list_models -----------------------------------------------------------

def _list_models(env, args):
    if not permissions.is_mcp_enabled(env):
        raise ToolError("MCP access is disabled on this Odoo instance.")
    records = env["mcp.enabled.model"].sudo().search([("active", "=", True)])
    names = records.mapped("model_name")
    ir_models = env["ir.model"].sudo().search([("model", "in", names)])
    display = {m.model: m.name for m in ir_models}
    models = []
    for rec in records:
        if rec.model_name not in display:
            continue
        models.append({
            "model": rec.model_name,
            "name": display[rec.model_name],
            "operations": {
                "read": rec.allow_read,
                "create": rec.allow_create,
                "write": rec.allow_write,
                "unlink": rec.allow_unlink,
            },
        })
    return {"structuredContent": {"models": models, "total": len(models)}}


register({
    "name": "list_models",
    "title": "List Models",
    "description": "List the Odoo models enabled for MCP access and their allowed operations.",
    "inputSchema": _NO_ARGS,
    "outputSchema": {
        "type": "object",
        "properties": {
            "models": {"type": "array", "items": {"type": "object"}},
            "total": {"type": "integer"},
        },
        "required": ["models"],
        "additionalProperties": True,
    },
    "annotations": {
        "title": "List Models",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    },
    "handler": _list_models,
})


# --- search_records --------------------------------------------------------

def _search_records(env, args):
    model = args.get("model")
    if not model or not isinstance(model, str):
        raise ToolError("model is required.")
    permissions.require(env, model, "read")

    pol = permissions.policy(env, model)
    domain = _clean_domain(args.get("domain")) + (pol.mcp_record_domain("read") if pol else [])
    raw_fields = args.get("fields")
    fields = _clean_fields(raw_fields) if raw_fields else formatters.smart_default_fields(env, model)
    if pol:
        fields = pol.mcp_filter_fields(fields, "read") or ["display_name"]
    offset = args.get("offset") or 0
    if not isinstance(offset, int) or offset < 0:
        raise ToolError("offset must be a non-negative integer.")
    limit = args.get("limit")
    default_limit, max_limit = _default_limit(env), _max_limit(env)
    if not limit or not isinstance(limit, int) or limit <= 0:
        limit = default_limit
    limit = min(limit, max_limit)
    order = args.get("order") if isinstance(args.get("order"), str) else None

    Model = env[model]
    total = Model.search_count(domain)
    records = Model.search_read(domain, fields, offset=offset, limit=limit, order=order)
    data = {
        "records": records,
        "total": total,
        "limit": limit,
        "offset": offset,
        "model": model,
    }
    # Resource links let the client pull the full record on demand.
    content = [{"type": "text", "text": "Found %d record(s); showing %d." % (total, len(records))}]
    for rec in records[:25]:
        rid = rec.get("id")
        if rid:
            content.append({
                "type": "resource_link",
                "uri": "odoo://%s/record/%s" % (model, rid),
                "name": str(rec.get("display_name") or rec.get("name") or rid),
                "mimeType": "application/json",
            })
    return {"content": content, "structuredContent": data}


register({
    "name": "search_records",
    "title": "Search Records",
    "description": "Search any MCP-enabled Odoo model with a domain filter and field selection.",
    "inputSchema": {
        "type": "object",
        "properties": {
            "model": {"type": "string", "description": "Technical model name, e.g. res.partner"},
            "domain": {"type": "array", "description": "Odoo domain as a list of leaves.", "items": {}},
            "fields": {"type": "array", "items": {"type": "string"}},
            "limit": {"type": "integer", "minimum": 1},
            "offset": {"type": "integer", "minimum": 0},
            "order": {"type": "string"},
        },
        "required": ["model"],
        "additionalProperties": False,
    },
    "outputSchema": {
        "type": "object",
        "properties": {
            "records": {"type": "array", "items": {"type": "object"}},
            "total": {"type": "integer"},
            "limit": {"type": "integer"},
            "offset": {"type": "integer"},
            "model": {"type": "string"},
        },
        "required": ["records", "total"],
        "additionalProperties": True,
    },
    "annotations": {
        "title": "Search Records",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    },
    "handler": _search_records,
})


# --- get_record ------------------------------------------------------------

def _get_record(env, args):
    model = args.get("model")
    record_id = args.get("record_id")
    if not model or not isinstance(model, str):
        raise ToolError("model is required.")
    if not isinstance(record_id, int) or record_id <= 0:
        raise ToolError("record_id must be a positive integer.")
    permissions.require(env, model, "read")

    pol = permissions.policy(env, model)
    raw_fields = args.get("fields")
    fields = _clean_fields(raw_fields) if raw_fields else formatters.smart_default_fields(env, model)
    if pol:
        fields = pol.mcp_filter_fields(fields, "read") or ["display_name"]
    extra = pol.mcp_record_domain("read") if pol else []
    if extra:
        rec = env[model].search([("id", "=", record_id)] + extra, limit=1)
    else:
        rec = env[model].browse(record_id).exists()
    if not rec:
        raise ToolError("Record %s/%s not found." % (model, record_id))
    data = formatters.safe_read(rec, fields)
    content = [
        {"type": "text", "text": formatters.record_to_text(env, model, data)},
        {"type": "resource_link", "uri": "odoo://%s/record/%s" % (model, record_id),
         "name": str(data.get("display_name") or record_id), "mimeType": "application/json"},
    ]
    return {"content": content, "structuredContent": {"record": data, "model": model}}


register({
    "name": "get_record",
    "title": "Get Record",
    "description": "Retrieve a single record by id from an MCP-enabled model.",
    "inputSchema": {
        "type": "object",
        "properties": {
            "model": {"type": "string"},
            "record_id": {"type": "integer", "minimum": 1},
            "fields": {"type": "array", "items": {"type": "string"}},
        },
        "required": ["model", "record_id"],
        "additionalProperties": False,
    },
    "outputSchema": {
        "type": "object",
        "properties": {
            "record": {"type": "object"},
            "model": {"type": "string"},
        },
        "required": ["record"],
        "additionalProperties": True,
    },
    "annotations": {
        "title": "Get Record",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    },
    "handler": _get_record,
})
