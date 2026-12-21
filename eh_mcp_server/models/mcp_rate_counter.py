"""Database-backed rate counter (fixed one-minute window, per user).

Correct under Odoo's prefork multi-worker model: the counter lives in the
database and is incremented with a single atomic upsert, so every worker sees
the same count. This is the direct fix for the incumbent's per-process dict,
which multiplies the effective limit by the worker count and resets on recycle.
"""

import time

from odoo import api, fields, models

WINDOW_SECONDS = 60


class McpRateCounter(models.Model):
    _name = "mcp.rate.counter"
    _description = "MCP Rate Counter"

    user_id = fields.Many2one("res.users", required=True, ondelete="cascade", index=True)
    window_start = fields.Integer(required=True, index=True, help="Epoch minute bucket")
    count = fields.Integer(default=0)

    def init(self):
        # Portable unique index (no _sql_constraints vs models.Constraint branch),
        # required for the ON CONFLICT upsert below to be atomic.
        self.env.cr.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS mcp_rate_counter_user_window_uniq "
            "ON mcp_rate_counter (user_id, window_start)"
        )

    @api.model
    def hit(self, user_id):
        """Atomically increment this user's counter for the current window.

        Returns the post-increment count for the current minute.
        """
        window = int(time.time()) // WINDOW_SECONDS
        sql = """
            INSERT INTO mcp_rate_counter (user_id, window_start, count, create_date, write_date)
            VALUES (%s, %s, 1, now() at time zone 'UTC', now() at time zone 'UTC')
            ON CONFLICT (user_id, window_start)
            DO UPDATE SET count = mcp_rate_counter.count + 1,
                          write_date = now() at time zone 'UTC'
            RETURNING count
        """
        # In production, commit the increment on an INDEPENDENT cursor so it
        # survives a rollback of the request transaction (a client must not
        # evade the limit by firing requests that later abort). In test mode we
        # use the shared cursor, since an independent commit would break the
        # test's transactional isolation.
        # Detect test mode portably across 16-19: under tests the cursor is a
        # TestCursor (registry.test_cr / in_test_mode were removed in 19).
        in_test = type(self.env.cr).__name__ == "TestCursor"
        if in_test:
            self.env.cr.execute(sql, (user_id, window))
            return self.env.cr.fetchone()[0]
        with self.env.registry.cursor() as cr:
            cr.execute(sql, (user_id, window))
            count = cr.fetchone()[0]
            cr.commit()
        return count

    @api.model
    def seconds_to_reset(self):
        return WINDOW_SECONDS - (int(time.time()) % WINDOW_SECONDS)

    @api.model
    def gc(self):
        """Delete counters older than two windows."""
        cutoff = int(time.time()) // WINDOW_SECONDS - 2
        stale = self.sudo().search([("window_start", "<", cutoff)])
        count = len(stale)
        stale.unlink()
        return count
