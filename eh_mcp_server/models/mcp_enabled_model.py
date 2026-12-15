"""Per-model MCP access configuration (model plus operation gate).

Superset of the field: same read/create/write/unlink booleans, with the same
default-deny posture (read on, writes off). Field-level and record-domain
policy are added in the Pro tier on top of this. Uniqueness is enforced with a
Python constraint so the model declaration stays portable across 16-19 without
branching _sql_constraints vs models.Constraint.
"""

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError


class McpEnabledModel(models.Model):
    _name = "mcp.enabled.model"
    _description = "MCP Enabled Model"
    _rec_name = "model_id"

    model_id = fields.Many2one(
        "ir.model",
        string="Model",
        required=True,
        index=True,
        ondelete="cascade",
    )
    model_name = fields.Char(
        related="model_id.model", string="Technical Name", store=True, readonly=True, index=True,
    )
    active = fields.Boolean(default=True)
    allow_read = fields.Boolean(string="Allow Read", default=True)
    allow_create = fields.Boolean(string="Allow Create", default=False)
    allow_write = fields.Boolean(string="Allow Update", default=False)
    allow_unlink = fields.Boolean(string="Allow Delete", default=False)
    notes = fields.Text()

    def init(self):
        # DB-level uniqueness closes the concurrent-create race the Python
        # constraint alone cannot. Portable across 16-19 (no _sql_constraints vs
        # models.Constraint branch), matching mcp.rate.counter.
        self.env.cr.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS mcp_enabled_model_model_id_uniq "
            "ON mcp_enabled_model (model_id)"
        )

    @api.constrains("model_id")
    def _check_unique_model(self):
        for rec in self:
            dup = self.search_count([
                ("model_id", "=", rec.model_id.id),
                ("id", "!=", rec.id),
            ])
            if dup:
                raise ValidationError(_("This model is already enabled for MCP access."))

    # --- Policy seam ------------------------------------------------------
    # CE defaults are permissive no-ops. The Pro tier inherits this model and
    # overrides these to enforce field masking, record domains, write caps, and
    # confirmation. Keeping the seam here means CE tools never fork for Pro.

    def mcp_record_domain(self, operation):
        """Extra domain to AND into reads/writes for this model (CE: none)."""
        return []

    def mcp_filter_fields(self, fields, operation):
        """Restrict the field list for reads/writes (CE: unchanged)."""
        return fields

    def mcp_check_values(self, values):
        """Raise if a write touches a forbidden field (CE: allow all)."""
        return True

    def mcp_check_count(self, operation, count):
        """Raise if a write/delete affects too many records (CE: no cap)."""
        return True

    def mcp_requires_confirmation(self, operation):
        """Whether the operation needs an explicit confirm flag (CE: no)."""
        return False

    def mcp_notify_change(self, ids, operation):
        """Notify subscribers that records changed (CE: no-op; Pro enqueues)."""
        return False

    @api.model
    def check_operation(self, model_name, operation):
        """True if model_name is enabled for the given operation."""
        if operation not in ("read", "create", "write", "unlink"):
            return False
        rec = self.search(
            [("model_name", "=", model_name), ("active", "=", True)], limit=1
        )
        if not rec:
            return False
        return bool(rec["allow_" + operation])
