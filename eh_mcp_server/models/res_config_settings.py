from odoo import api, fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    eh_mcp_enabled = fields.Boolean(
        string="Enable MCP Server",
        help="Master switch. When off, the /mcp endpoint denies all access.",
        config_parameter="eh_mcp.enabled",
        default=False,
    )
    eh_mcp_default_limit = fields.Integer(
        string="Default Record Limit",
        config_parameter="eh_mcp.default_limit",
        default=10,
    )
    eh_mcp_max_limit = fields.Integer(
        string="Maximum Record Limit",
        config_parameter="eh_mcp.max_limit",
        default=100,
    )
    eh_mcp_rate_limit = fields.Integer(
        string="Requests per Minute",
        help="Per-key request ceiling. Enforcement lands in Phase 1.",
        config_parameter="eh_mcp.rate_limit",
        default=300,
    )
    eh_mcp_enable_logging = fields.Boolean(
        string="Enable Audit Logging",
        config_parameter="eh_mcp.enable_logging",
        default=True,
    )
    eh_mcp_log_retention_days = fields.Integer(
        string="Log Retention (days)",
        config_parameter="eh_mcp.log_retention_days",
        default=30,
    )
    eh_mcp_session_idle_minutes = fields.Integer(
        string="Session Idle Timeout (minutes)",
        config_parameter="eh_mcp.session_idle_minutes",
        default=60,
    )

    @api.model
    def get_values(self):
        res = super().get_values()
        params = self.env["ir.config_parameter"].sudo()
        res.update(
            eh_mcp_enabled=params.get_param("eh_mcp.enabled", "False") == "True",
            eh_mcp_default_limit=int(params.get_param("eh_mcp.default_limit", "10")),
            eh_mcp_max_limit=int(params.get_param("eh_mcp.max_limit", "100")),
            eh_mcp_rate_limit=int(params.get_param("eh_mcp.rate_limit", "300")),
            eh_mcp_enable_logging=params.get_param("eh_mcp.enable_logging", "True") == "True",
            eh_mcp_log_retention_days=int(params.get_param("eh_mcp.log_retention_days", "30")),
            eh_mcp_session_idle_minutes=int(params.get_param("eh_mcp.session_idle_minutes", "60")),
        )
        return res
