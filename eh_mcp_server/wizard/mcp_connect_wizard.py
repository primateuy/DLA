"""Connection wizard: mint a scoped MCP key and show the connection details.

Two clicks to connect: open the wizard, generate a key, copy the endpoint URL
and key into any MCP-compatible client. No local bridge, no config files.
"""

from odoo import _, fields, models


class McpConnectWizard(models.TransientModel):
    _name = "mcp.connect.wizard"
    _description = "MCP Connect Wizard"

    name = fields.Char(string="Key Label", default="MCP Key", required=True)
    expiration_date = fields.Datetime(string="Expiration (optional)")
    server_url = fields.Char(string="MCP Endpoint", compute="_compute_server_url")
    generated_key = fields.Char(string="API Key", readonly=True)
    instructions = fields.Text(
        string="Notes", readonly=True,
        default="Set a label (and an optional expiry), then click Generate Key. "
                "The key is shown once, so copy it immediately.",
    )

    def _compute_server_url(self):
        base = self.env["ir.config_parameter"].sudo().get_param("web.base.url", "")
        for rec in self:
            rec.server_url = "%s/mcp" % base.rstrip("/") if base else "/mcp"

    def action_generate(self):
        self.ensure_one()
        key = self.env["res.users.apikeys"]._mcp_generate(self.name, self.expiration_date)
        self.generated_key = key
        self.instructions = _(
            "Copy this key now. It is shown once. Point your MCP client at the "
            "endpoint URL above and send this key as an Authorization: Bearer "
            "header (or X-API-Key). The key carries your user's permissions."
        )
        return {
            "type": "ir.actions.act_window",
            "res_model": "mcp.connect.wizard",
            "res_id": self.id,
            "view_mode": "form",
            "target": "new",
        }
