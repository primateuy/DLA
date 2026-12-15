"""Database-backed MCP session registry.

Streamable HTTP sessions live in the database, not in a per-worker Python dict,
so they are correct under Odoo's prefork multi-worker model (the incumbent's
in-memory approach is not). A cron sweeps idle sessions.
"""

import secrets
from datetime import timedelta

from odoo import api, fields, models


class McpSession(models.Model):
    _name = "mcp.session"
    _description = "MCP Session"
    _order = "last_seen desc"
    _rec_name = "session_id"

    session_id = fields.Char(required=True, index=True, readonly=True)
    user_id = fields.Many2one("res.users", string="User", required=True, ondelete="cascade", index=True)
    protocol_version = fields.Char(readonly=True)
    client_name = fields.Char(readonly=True)
    client_version = fields.Char(readonly=True)
    log_level = fields.Char(default="info", help="RFC 5424 minimum level for log notifications")
    client_capabilities = fields.Text(help="JSON of the client's declared capabilities")
    last_seen = fields.Datetime(default=fields.Datetime.now, readonly=True)

    @api.model
    def new_session(self, user_id, protocol_version=None, client_info=None, capabilities=None):
        """Create a session and return its cryptographically secure id."""
        import json
        sid = secrets.token_urlsafe(32)
        client_info = client_info or {}
        self.sudo().create({
            "session_id": sid,
            "user_id": user_id,
            "protocol_version": protocol_version,
            "client_name": client_info.get("name"),
            "client_version": client_info.get("version"),
            "client_capabilities": json.dumps(capabilities or {}),
        })
        return sid

    def supports(self, capability):
        """True if the client declared the given top-level capability."""
        self.ensure_one()
        import json
        try:
            caps = json.loads(self.client_capabilities or "{}")
        except ValueError:
            return False
        return capability in caps

    @api.model
    def resolve(self, session_id):
        """Return the session record for a valid, non-idle id, else empty.

        Enforces the idle timeout on the request path (the gc cron only does
        physical deletion), so an idle-expired id resolves to nothing (treated
        as 404 by the controller) rather than staying live until the sweep.
        """
        if not session_id:
            return self.browse()
        domain = [("session_id", "=", session_id)]
        try:
            idle = int(self.env["ir.config_parameter"].sudo().get_param(
                "eh_mcp.session_idle_minutes", "60"))
        except (TypeError, ValueError):
            idle = 60
        if idle > 0:
            domain.append(("last_seen", ">=", fields.Datetime.now() - timedelta(minutes=idle)))
        return self.sudo().search(domain, limit=1)

    def touch(self):
        for rec in self:
            rec.sudo().last_seen = fields.Datetime.now()

    @api.model
    def gc(self, idle_minutes=None):
        """Delete sessions idle beyond the configured window (0 disables)."""
        if idle_minutes is None:
            idle_minutes = int(
                self.env["ir.config_parameter"].sudo().get_param(
                    "eh_mcp.session_idle_minutes", "60"
                )
            )
        if idle_minutes <= 0:
            return 0
        cutoff = fields.Datetime.now() - timedelta(minutes=idle_minutes)
        stale = self.sudo().search([("last_seen", "<", cutoff)])
        count = len(stale)
        stale.unlink()
        return count
