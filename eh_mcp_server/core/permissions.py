"""MCP access checks: global switch plus per-model operation gate.

These checks run in ADDITION to Odoo's own ACLs and record rules. The tool
handlers run in an environment bound to the API key's user, so Odoo security is
always enforced underneath. This layer only ever narrows access further; it
never elevates. Field-level and record-domain policy arrive in the Pro tier.
"""

VALID_OPERATIONS = ("read", "create", "write", "unlink")

# XML-RPC / ORM method to MCP operation. Unmapped methods are denied by default.
METHOD_OPERATION = {
    "read": "read",
    "search": "read",
    "search_read": "read",
    "search_count": "read",
    "fields_get": "read",
    "read_group": "read",
    "formatted_read_group": "read",
    "name_search": "read",
    "default_get": "read",
    "create": "create",
    "write": "write",
    "message_post": "write",
    "unlink": "unlink",
}


def is_mcp_enabled(env):
    """Global master switch (default off, admin opts in)."""
    return (
        env["ir.config_parameter"].sudo().get_param("eh_mcp.enabled", "False")
        == "True"
    )


def model_exists(env, model_name):
    return bool(
        env["ir.model"].sudo().search([("model", "=", model_name)], limit=1)
    )


def check_operation(env, model_name, operation):
    """True if the model is MCP-enabled for this operation.

    Does not raise; callers decide how to surface a denial.
    """
    if operation not in VALID_OPERATIONS:
        return False
    if not is_mcp_enabled(env):
        return False
    return env["mcp.enabled.model"].sudo().check_operation(model_name, operation)


def policy(env, model_name):
    """Return the enabled-model record for policy hooks (or empty recordset)."""
    return env["mcp.enabled.model"].sudo().search(
        [("model_name", "=", model_name), ("active", "=", True)], limit=1
    )


def require(env, model_name, operation):
    """Raise ToolError with a clear message if access is not allowed."""
    from .registry import ToolError

    if not is_mcp_enabled(env):
        raise ToolError("MCP access is disabled on this Odoo instance.")
    if not model_exists(env, model_name):
        raise ToolError("Model '%s' does not exist." % model_name)
    if not check_operation(env, model_name, operation):
        raise ToolError(
            "Access denied: model '%s' is not enabled for '%s' over MCP."
            % (model_name, operation)
        )
