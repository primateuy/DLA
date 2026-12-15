"""MCP audit log.

Records auth, tool calls, permission denials, and errors. Writes are guarded so
they never break read-only or test transactions. Retention is handled by a cron.
"""

import logging
from datetime import datetime, timedelta

from odoo import api, fields, models

_logger = logging.getLogger(__name__)

_MAX_TEXT = 10000


class McpLog(models.Model):
    _name = "mcp.log"
    _description = "MCP Activity Log"
    _order = "create_date desc"
    _rec_name = "event_type"

    event_type = fields.Selection(
        [
            ("auth_success", "Authentication Success"),
            ("auth_failure", "Authentication Failure"),
            ("tool_call", "Tool Call"),
            ("permission_denied", "Permission Denied"),
            ("rate_limit", "Rate Limit Exceeded"),
            ("error", "Error"),
        ],
        required=True,
        index=True,
    )
    user_id = fields.Many2one("res.users", string="User", index=True)
    ip_address = fields.Char(size=45)
    session_id = fields.Char(index=True)
    protocol_version = fields.Char()
    endpoint = fields.Char()
    tool_name = fields.Char(index=True)
    model_name = fields.Char(index=True)
    operation = fields.Char()
    duration_ms = fields.Integer()
    error_code = fields.Char()
    error_message = fields.Text()

    @api.model
    def log_event(self, event_type, **vals):
        """Create a log row, guarded against disabled logging and bad cursors."""
        params = self.env["ir.config_parameter"].sudo()
        if params.get_param("eh_mcp.enable_logging", "True") != "True":
            return self.browse()
        if self.env.context.get("skip_mcp_logging"):
            return self.browse()
        if getattr(self.env.cr, "readonly", False):
            return self.browse()

        data = {"event_type": event_type}
        data.update({k: v for k, v in vals.items() if k in self._fields})
        if data.get("error_message") and len(str(data["error_message"])) > _MAX_TEXT:
            data["error_message"] = str(data["error_message"])[:_MAX_TEXT] + "... [truncated]"
        try:
            return self.sudo().create(data)
        except Exception as exc:  # pragma: no cover - never let logging break a call
            _logger.debug("MCP log write failed: %s", exc)
            return self.browse()

    @api.model
    def cleanup(self, days=None):
        if days is None:
            days = int(
                self.env["ir.config_parameter"].sudo().get_param(
                    "eh_mcp.log_retention_days", "30"
                )
            )
        if days <= 0:
            return 0
        cutoff = fields.Datetime.now() - timedelta(days=days)
        old = self.sudo().search([("create_date", "<", cutoff)])
        count = len(old)
        old.unlink()
        return count
