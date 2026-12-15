"""Rate-limit gate used by the /mcp controller.

Thin wrapper over mcp.rate.counter. Reads the per-minute ceiling from config
(eh_mcp.rate_limit, 0 disables) and reports whether the caller is within it plus
the seconds until the window resets (for Retry-After).
"""


def limit(env):
    try:
        return int(env["ir.config_parameter"].sudo().get_param("eh_mcp.rate_limit", "300"))
    except (TypeError, ValueError):
        return 300


def check(env, user_id):
    """Return (allowed, retry_after_seconds). Records the hit when limiting is on."""
    ceiling = limit(env)
    if ceiling <= 0:
        return True, 0
    count = env["mcp.rate.counter"].sudo().hit(user_id)
    if count > ceiling:
        return False, env["mcp.rate.counter"].sudo().seconds_to_reset()
    return True, 0
