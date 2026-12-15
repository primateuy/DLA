"""Write tools: create, update, delete, batch_write, post_message.

Every write runs in an environment bound to the API key's user, so Odoo ACLs and
record rules apply on top of the MCP permission gate. Writes also run through the
policy seam (permissions.policy -> mcp.enabled.model hooks), which is a no-op in
CE and enforces field deny-lists, record domains, count caps, and confirmation in
the Pro tier. `preview` performs a dry-run; batch_write is all-or-nothing.
"""

from odoo import release

from . import permissions, formatters
from .protocol import JsonRpcError, URL_ELICITATION_REQUIRED
from .registry import register, ToolError


class _PreviewRollback(Exception):
    """Internal signal to roll back a preview savepoint."""


def _batch_max(env):
    try:
        return int(env["ir.config_parameter"].sudo().get_param("eh_mcp.batch_max", "200"))
    except (TypeError, ValueError):
        return 200


def _record_url(env, model, record_id):
    base = env["ir.config_parameter"].sudo().get_param("web.base.url", "").rstrip("/")
    if release.version_info[0] >= 18:
        return "%s/odoo/%s/%s" % (base, model, record_id)
    return "%s/web#id=%s&model=%s&view_type=form" % (base, record_id, model)


def _require_dict(values, label="values"):
    if not isinstance(values, dict) or not values:
        raise ToolError("%s must be a non-empty object." % label)
    return values


def _target(env, model, record_id, pol, operation):
    """Resolve a target record, enforcing the policy record domain."""
    extra = pol.mcp_record_domain(operation) if pol else []
    if extra:
        rec = env[model].search([("id", "=", record_id)] + extra, limit=1)
    else:
        rec = env[model].browse(record_id).exists()
    if not rec:
        raise ToolError("Record %s/%s not found." % (model, record_id))
    return rec


def _confirm_gate(env, pol, operation, args):
    if not (pol and pol.mcp_requires_confirmation(operation)
            and not args.get("confirm") and not args.get("preview")):
        return
    # If the client supports elicitation, ask for out-of-band confirmation via
    # URL elicitation (spec error -32042). Otherwise, require the confirm flag.
    sid = env.context.get("mcp_session_id")
    session = env["mcp.session"].sudo().resolve(sid) if sid else None
    if session and session.supports("elicitation"):
        base = env["ir.config_parameter"].sudo().get_param("web.base.url", "").rstrip("/")
        raise JsonRpcError(
            URL_ELICITATION_REQUIRED,
            "This %s operation requires confirmation." % operation,
            {"elicitations": [{
                "message": "Confirm the %s operation." % operation,
                "url": "%s/odoo" % base if base else "/odoo",
            }]},
        )
    raise ToolError(
        "This %s operation requires confirmation. Re-send with confirm=true, "
        "or preview=true to see the effect first." % operation
    )


_WRITE_PROPS = {
    "preview": {"type": "boolean", "default": False,
                "description": "Dry-run: validate and report the effect without committing."},
    "confirm": {"type": "boolean", "default": False,
                "description": "Explicit confirmation for guarded operations."},
}


# --- create_record ---------------------------------------------------------

def _create_record(env, args):
    model = args.get("model")
    if not model or not isinstance(model, str):
        raise ToolError("model is required.")
    values = _require_dict(args.get("values"))
    permissions.require(env, model, "create")
    pol = permissions.policy(env, model)
    if pol:
        pol.mcp_check_values(values)
    _confirm_gate(env, pol,"create", args)
    if args.get("preview"):
        return {"structuredContent": {"preview": True, "operation": "create",
                                      "model": model, "would_create": values}}
    with env.cr.savepoint():
        rec = env[model].create(values)
    if pol:
        pol.mcp_notify_change([rec.id], "create")
    return {"structuredContent": {
        "success": True, "id": rec.id, "display_name": rec.display_name,
        "url": _record_url(env, model, rec.id), "model": model,
    }}


register({
    "name": "create_record",
    "title": "Create Record",
    "description": "Create a record in an MCP-enabled model. Requires create permission.",
    "inputSchema": {
        "type": "object",
        "properties": dict({"model": {"type": "string"}, "values": {"type": "object"}}, **_WRITE_PROPS),
        "required": ["model", "values"],
        "additionalProperties": False,
    },
    "annotations": {"title": "Create Record", "readOnlyHint": False,
                    "destructiveHint": False, "idempotentHint": False, "openWorldHint": True},
    "handler": _create_record,
})


# --- update_record ---------------------------------------------------------

def _update_record(env, args):
    model = args.get("model")
    record_id = args.get("record_id")
    if not model or not isinstance(model, str):
        raise ToolError("model is required.")
    if not isinstance(record_id, int) or record_id <= 0:
        raise ToolError("record_id must be a positive integer.")
    values = _require_dict(args.get("values"))
    permissions.require(env, model, "write")
    pol = permissions.policy(env, model)
    if pol:
        pol.mcp_check_values(values)
    rec = _target(env, model, record_id, pol, "write")
    _confirm_gate(env, pol,"write", args)
    if args.get("preview"):
        before = formatters.safe_read(rec, list(values.keys()))
        diff = {k: {"from": before.get(k), "to": values[k]} for k in values}
        return {"structuredContent": {"preview": True, "operation": "write",
                                      "id": rec.id, "diff": diff}}
    with env.cr.savepoint():
        rec.write(values)
    if pol:
        pol.mcp_notify_change([rec.id], "write")
    return {"structuredContent": {
        "success": True, "id": rec.id, "display_name": rec.display_name,
        "url": _record_url(env, model, rec.id), "model": model,
    }}


register({
    "name": "update_record",
    "title": "Update Record",
    "description": "Update a record in an MCP-enabled model. Requires update permission.",
    "inputSchema": {
        "type": "object",
        "properties": dict({
            "model": {"type": "string"},
            "record_id": {"type": "integer", "minimum": 1},
            "values": {"type": "object"},
        }, **_WRITE_PROPS),
        "required": ["model", "record_id", "values"],
        "additionalProperties": False,
    },
    "annotations": {"title": "Update Record", "readOnlyHint": False,
                    "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
    "handler": _update_record,
})


# --- delete_record ---------------------------------------------------------

def _delete_record(env, args):
    model = args.get("model")
    record_id = args.get("record_id")
    if not model or not isinstance(model, str):
        raise ToolError("model is required.")
    if not isinstance(record_id, int) or record_id <= 0:
        raise ToolError("record_id must be a positive integer.")
    permissions.require(env, model, "unlink")
    pol = permissions.policy(env, model)
    rec = _target(env, model, record_id, pol, "unlink")
    if pol:
        pol.mcp_check_count("unlink", 1)
    name = rec.display_name or ("ID %s" % record_id)
    _confirm_gate(env, pol,"unlink", args)
    if args.get("preview"):
        return {"structuredContent": {"preview": True, "operation": "unlink",
                                      "would_delete": {"id": record_id, "name": name}}}
    with env.cr.savepoint():
        rec.unlink()
    if pol:
        pol.mcp_notify_change([record_id], "unlink")
    return {"structuredContent": {"success": True, "deleted_id": record_id,
                                  "deleted_name": name, "model": model}}


register({
    "name": "delete_record",
    "title": "Delete Record",
    "description": "Delete a record from an MCP-enabled model. Requires delete permission.",
    "inputSchema": {
        "type": "object",
        "properties": dict({
            "model": {"type": "string"},
            "record_id": {"type": "integer", "minimum": 1},
        }, **_WRITE_PROPS),
        "required": ["model", "record_id"],
        "additionalProperties": False,
    },
    "annotations": {"title": "Delete Record", "readOnlyHint": False,
                    "destructiveHint": True, "idempotentHint": False, "openWorldHint": False},
    "handler": _delete_record,
})


# --- batch_write -----------------------------------------------------------

def _do_batch(env, model, operation, items, pol=None):
    Model = env[model]
    # Same record-domain enforcement as single-record writes: a batch must not
    # be a way around a Pro key's mcp_domain.
    extra = pol.mcp_record_domain(operation) if pol else []
    ids = []
    if operation == "create":
        for values in items:
            _require_dict(values, "each create item")
        ids = Model.create(items).ids
    elif operation == "write":
        for item in items:
            if not isinstance(item, dict) or "id" not in item or "values" not in item:
                raise ToolError("each write item needs 'id' and 'values'.")
            rid = int(item["id"])
            rec = (Model.search([("id", "=", rid)] + extra, limit=1) if extra
                   else Model.browse(rid).exists())
            if not rec:
                raise ToolError("Record %s/%s not found." % (model, item["id"]))
            _require_dict(item["values"], "each write values")
            rec.write(item["values"])
            ids.append(rec.id)
    else:  # unlink
        wanted = [int(i) for i in items]
        recs = (Model.search([("id", "in", wanted)] + extra) if extra
                else Model.browse(wanted).exists())
        if len(recs) != len(set(wanted)):
            raise ToolError("One or more records to delete were not found.")
        ids = recs.ids
        recs.unlink()
    return ids


def _batch_write(env, args):
    model = args.get("model")
    operation = args.get("operation")
    items = args.get("items")
    if not model or not isinstance(model, str):
        raise ToolError("model is required.")
    if operation not in ("create", "write", "unlink"):
        raise ToolError("operation must be create, write, or unlink.")
    if not isinstance(items, list) or not items:
        raise ToolError("items must be a non-empty list.")
    cap = _batch_max(env)
    if len(items) > cap:
        raise ToolError("Batch of %s exceeds the limit of %s." % (len(items), cap))
    permissions.require(env, model, operation)
    pol = permissions.policy(env, model)
    if pol:
        pol.mcp_check_count(operation, len(items))
        if operation in ("create", "write"):
            for item in items:
                pol.mcp_check_values(item if operation == "create" else (item or {}).get("values", {}))
    _confirm_gate(env, pol,operation, args)

    if args.get("preview"):
        captured = {"ids": []}
        try:
            with env.cr.savepoint():
                captured["ids"] = _do_batch(env, model, operation, items, pol)
                raise _PreviewRollback()
        except _PreviewRollback:
            pass
        return {"structuredContent": {"preview": True, "operation": operation,
                                      "count": len(captured["ids"]), "model": model}}

    with env.cr.savepoint():
        ids = _do_batch(env, model, operation, items, pol)
    if pol:
        pol.mcp_notify_change(ids, operation)
    return {"structuredContent": {"success": True, "operation": operation,
                                  "count": len(ids), "ids": ids, "model": model}}


register({
    "name": "batch_write",
    "title": "Batch Write",
    "description": "Create, update, or delete many records in one all-or-nothing transaction.",
    "inputSchema": {
        "type": "object",
        "properties": dict({
            "model": {"type": "string"},
            "operation": {"type": "string", "enum": ["create", "write", "unlink"]},
            "items": {"type": "array", "items": {}},
        }, **_WRITE_PROPS),
        "required": ["model", "operation", "items"],
        "additionalProperties": False,
    },
    "annotations": {"title": "Batch Write", "readOnlyHint": False,
                    "destructiveHint": True, "idempotentHint": False, "openWorldHint": True},
    "execution": {"taskSupport": "optional"},
    "handler": _batch_write,
})


# --- post_message ----------------------------------------------------------

_SUBTYPES = {"note": "mail.mt_note", "comment": "mail.mt_comment"}


def _post_message(env, args):
    model = args.get("model")
    record_id = args.get("record_id")
    body = args.get("body")
    if not model or not isinstance(model, str):
        raise ToolError("model is required.")
    if not isinstance(record_id, int) or record_id <= 0:
        raise ToolError("record_id must be a positive integer.")
    if not body or not isinstance(body, str):
        raise ToolError("body is required.")
    permissions.require(env, model, "write")
    pol = permissions.policy(env, model)
    rec = _target(env, model, record_id, pol, "write")

    subtype = args.get("subtype", "note")
    if subtype not in _SUBTYPES:
        raise ToolError("subtype must be 'note' or 'comment'.")

    post_body = body
    # Only mark HTML as safe for INTERNAL users. A non-internal user holding an
    # MCP key must not be able to store raw HTML in the chatter (stored XSS), so
    # their body stays a str and message_post escapes it. This mirrors Odoo 19's
    # own _is_internal gate and applies it on 16-18 too.
    if args.get("body_is_html") and env.user._is_internal():
        from markupsafe import Markup
        post_body = Markup(body)

    kwargs = {
        "body": post_body,
        "subtype_xmlid": _SUBTYPES[subtype],
        "message_type": args.get("message_type", "comment"),
    }
    if args.get("partner_ids"):
        kwargs["partner_ids"] = args["partner_ids"]
    if args.get("attachment_ids"):
        kwargs["attachment_ids"] = args["attachment_ids"]

    try:
        message = rec.message_post(**kwargs)
    except AttributeError as exc:
        raise ToolError("Model '%s' does not support chatter messages." % model) from exc

    message_id = message.id if hasattr(message, "id") else int(message)
    return {"structuredContent": {"success": True, "message_id": message_id, "model": model}}


register({
    "name": "post_message",
    "title": "Post Message",
    "description": "Post a message to a record's chatter (models with mail.thread).",
    "inputSchema": {
        "type": "object",
        "properties": {
            "model": {"type": "string"},
            "record_id": {"type": "integer", "minimum": 1},
            "body": {"type": "string"},
            "subtype": {"type": "string", "enum": ["note", "comment"], "default": "note"},
            "message_type": {"type": "string", "enum": ["comment", "notification"], "default": "comment"},
            "partner_ids": {"type": "array", "items": {"type": "integer"}},
            "attachment_ids": {"type": "array", "items": {"type": "integer"}},
            "body_is_html": {"type": "boolean", "default": False},
        },
        "required": ["model", "record_id", "body"],
        "additionalProperties": False,
    },
    "annotations": {"title": "Post Message", "readOnlyHint": False,
                    "destructiveHint": False, "idempotentHint": False, "openWorldHint": True},
    "handler": _post_message,
})
