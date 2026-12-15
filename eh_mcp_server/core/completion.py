"""completion/complete: autocomplete for prompt and resource-template arguments.

The competitor completes only the tool `model` argument. We complete `model`
for prompts and resource templates against the enabled-model list, filtered by
the value typed so far.
"""

from . import permissions
from .protocol import JsonRpcError, INVALID_PARAMS

_MAX = 100


def _model_names(env, prefix):
    if not permissions.is_mcp_enabled(env):
        return []
    records = env["mcp.enabled.model"].sudo().search([("active", "=", True)])
    names = [r.model_name for r in records if r.model_name]
    prefix = (prefix or "").lower()
    if prefix:
        names = [n for n in names if prefix in n.lower()]
    return sorted(names)


def complete(env, params):
    ref = (params or {}).get("ref") or {}
    argument = (params or {}).get("argument") or {}
    ref_type = ref.get("type")
    if ref_type not in ("ref/prompt", "ref/resource"):
        raise JsonRpcError(INVALID_PARAMS, "Unsupported completion ref type")

    values = []
    if argument.get("name") == "model":
        values = _model_names(env, argument.get("value"))

    capped = values[:_MAX]
    return {"completion": {
        "values": capped,
        "total": len(values),
        "hasMore": len(values) > _MAX,
    }}
