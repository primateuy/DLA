"""MCP resources: list, templates, and read, with real query-parameter routing.

The competitor's resources cannot carry query parameters (a FastMCP limitation),
so all filtering must go through their search tool. Ours parse RFC 6570 style
query strings on the odoo:// URIs and route them, and every read returns both a
human text rendering and a machine JSON rendering.

URI shapes:
  odoo://{model}/record/{id}
  odoo://{model}/fields
  odoo://{model}/count{?domain}
  odoo://{model}/search{?domain,fields,limit,offset,order}
"""

import base64
import json
from urllib.parse import urlparse, parse_qs

from . import permissions, formatters
from .protocol import JsonRpcError, INVALID_PARAMS, RESOURCE_NOT_FOUND

_PAGE = 100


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


def templates():
    return [
        {"uriTemplate": "odoo://{model}/record/{record_id}", "name": "Record",
         "title": "Odoo record", "description": "A single record by id.",
         "mimeType": "application/json"},
        {"uriTemplate": "odoo://{model}/fields", "name": "Fields",
         "title": "Model fields", "description": "Field metadata for a model.",
         "mimeType": "application/json"},
        {"uriTemplate": "odoo://{model}/count{?domain}", "name": "Count",
         "title": "Record count", "description": "Count records matching an optional domain.",
         "mimeType": "application/json"},
        {"uriTemplate": "odoo://{model}/search{?domain,fields,limit,offset,order}",
         "name": "Search", "title": "Search records",
         "description": "Search with a domain, field selection, and pagination.",
         "mimeType": "application/json"},
    ]


def list_templates(env, cursor=None):
    return {"resourceTemplates": templates()}


def list_resources(env, cursor=None):
    """Concrete, parameter-free resources: fields and count per enabled model."""
    if not permissions.is_mcp_enabled(env):
        return {"resources": []}
    records = env["mcp.enabled.model"].sudo().search([("active", "=", True)])
    items = []
    for rec in records:
        if not rec.allow_read:
            continue
        m = rec.model_name
        items.append({"uri": "odoo://%s/fields" % m, "name": "%s fields" % m,
                      "mimeType": "application/json"})
        items.append({"uri": "odoo://%s/count" % m, "name": "%s count" % m,
                      "mimeType": "application/json"})
    start = 0
    if cursor:
        try:
            start = int(base64.urlsafe_b64decode(cursor.encode()).decode())
        except Exception as exc:  # noqa: BLE001
            raise JsonRpcError(INVALID_PARAMS, "Invalid cursor") from exc
    page = items[start:start + _PAGE]
    out = {"resources": page}
    if start + _PAGE < len(items):
        out["nextCursor"] = base64.urlsafe_b64encode(str(start + _PAGE).encode()).decode()
    return out


def _parse_uri(uri):
    parsed = urlparse(uri)
    if parsed.scheme != "odoo":
        raise JsonRpcError(RESOURCE_NOT_FOUND, "Unsupported URI scheme", {"uri": uri})
    model = parsed.netloc
    parts = [p for p in parsed.path.split("/") if p]
    query = parse_qs(parsed.query)
    return model, parts, query


def _q_domain(query):
    raw = query.get("domain", [None])[0]
    if not raw:
        return []
    try:
        return json.loads(raw)
    except ValueError as exc:
        raise JsonRpcError(INVALID_PARAMS, "domain must be JSON") from exc


def _contents(uri, data):
    """Return both a JSON content and a text content for a resource read."""
    return {"contents": [
        {"uri": uri, "mimeType": "application/json",
         "text": json.dumps(data, default=str, ensure_ascii=False, indent=2)},
    ]}


def read(env, uri):
    model, parts, query = _parse_uri(uri)
    if not model:
        raise JsonRpcError(RESOURCE_NOT_FOUND, "Missing model in URI", {"uri": uri})
    if not permissions.is_mcp_enabled(env):
        raise JsonRpcError(RESOURCE_NOT_FOUND, "MCP disabled", {"uri": uri})
    if not permissions.check_operation(env, model, "read"):
        raise JsonRpcError(RESOURCE_NOT_FOUND,
                           "Model '%s' is not enabled for read." % model, {"uri": uri})

    Model = env[model]
    pol = permissions.policy(env, model)
    pol_domain = pol.mcp_record_domain("read") if pol else []

    if parts[:1] == ["record"] and len(parts) == 2:
        try:
            rid = int(parts[1])
        except ValueError as exc:
            raise JsonRpcError(INVALID_PARAMS, "record id must be an integer") from exc
        rec = Model.search([("id", "=", rid)] + pol_domain, limit=1) if pol_domain \
            else Model.browse(rid).exists()
        if not rec:
            raise JsonRpcError(RESOURCE_NOT_FOUND, "Record not found", {"uri": uri})
        # Safe smart subset, not every field, and field-by-field fallback so one
        # inaccessible/broken field never fails the whole read.
        fields = formatters.smart_default_fields(env, model)
        if pol:
            fields = pol.mcp_filter_fields(fields, "read") or ["display_name"]
        values = formatters.safe_read(rec, fields)
        text = formatters.record_to_text(env, model, values)
        return {"contents": [
            {"uri": uri, "mimeType": "text/plain", "text": text},
            {"uri": uri, "mimeType": "application/json",
             "text": json.dumps(values, default=str, ensure_ascii=False)},
        ]}

    if parts == ["fields"]:
        fg = Model.fields_get()
        names = pol.mcp_filter_fields(list(fg), "read") if pol else list(fg)
        slim = {n: {k: fg[n].get(k) for k in ("type", "string", "required", "relation")
                    if fg[n].get(k)} for n in names if n in fg}
        return _contents(uri, {"model": model, "fields": slim})

    if parts == ["count"]:
        return _contents(uri, {"model": model,
                               "count": Model.search_count(_q_domain(query) + pol_domain)})

    if parts == ["search"]:
        domain = _q_domain(query) + pol_domain
        fields = None
        if query.get("fields"):
            fields = [f for f in query["fields"][0].split(",") if f]
        if not fields:
            fields = formatters.smart_default_fields(env, model)
        if pol:
            fields = pol.mcp_filter_fields(fields, "read") or ["display_name"]
        limit = _default_limit(env)
        if query.get("limit"):
            try:
                limit = min(int(query["limit"][0]), _max_limit(env))
            except ValueError:
                pass
        offset = 0
        if query.get("offset"):
            try:
                offset = max(0, int(query["offset"][0]))
            except ValueError:
                pass
        order = query.get("order", [None])[0]
        total = Model.search_count(domain)
        recs = Model.search_read(domain, fields, offset=offset, limit=limit, order=order)
        return _contents(uri, {"model": model, "records": recs, "total": total,
                               "limit": limit, "offset": offset})

    raise JsonRpcError(RESOURCE_NOT_FOUND, "Unknown resource path", {"uri": uri})
