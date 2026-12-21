"""MCP prompts: curated, argument-completing templates.

The competitor ships zero prompts (capability false). We ship a small, useful
set that guides the assistant to the right tools. Prompts are data, so vertical
packs can register more.
"""

from .protocol import JsonRpcError, INVALID_PARAMS

PROMPTS = []
_BY_NAME = {}


def register(prompt):
    if prompt["name"] in _BY_NAME:
        PROMPTS[:] = [p for p in PROMPTS if p["name"] != prompt["name"]]
    PROMPTS.append(prompt)
    _BY_NAME[prompt["name"]] = prompt
    return prompt


def _public(prompt):
    return {k: prompt[k] for k in ("name", "title", "description", "arguments") if k in prompt}


def list_prompts(env, cursor=None):
    return {"prompts": [_public(p) for p in PROMPTS]}


def get_prompt(env, params):
    name = (params or {}).get("name")
    args = (params or {}).get("arguments") or {}
    prompt = _BY_NAME.get(name)
    if not prompt:
        raise JsonRpcError(INVALID_PARAMS, "Unknown prompt: %s" % name)
    for arg in prompt.get("arguments", []):
        if arg.get("required") and not args.get(arg["name"]):
            raise JsonRpcError(INVALID_PARAMS, "Missing required argument: %s" % arg["name"])
    text = prompt["render"](args)
    return {
        "description": prompt.get("description", ""),
        "messages": [{"role": "user", "content": {"type": "text", "text": text}}],
    }


register({
    "name": "summarize_record",
    "title": "Summarize a record",
    "description": "Summarize one Odoo record in plain language.",
    "arguments": [
        {"name": "model", "description": "Technical model name", "required": True},
        {"name": "record_id", "description": "Record id", "required": True},
    ],
    "render": lambda a: (
        "Use the get_record tool on model '%(model)s' id %(record_id)s, then "
        "summarize the record in a few clear sentences, highlighting status, "
        "key figures, and related parties." % a
    ),
})

register({
    "name": "draft_followup",
    "title": "Draft a follow-up",
    "description": "Draft a follow-up message for a record (for example a lead or invoice).",
    "arguments": [
        {"name": "model", "description": "Technical model name", "required": True},
        {"name": "record_id", "description": "Record id", "required": True},
        {"name": "tone", "description": "Tone, e.g. friendly or formal", "required": False},
    ],
    "render": lambda a: (
        "Read model '%(model)s' id %(record_id)s with get_record. Draft a %(tone)s "
        "follow-up message appropriate to that record. Do not send it; return the "
        "draft for review." % {"model": a.get("model"), "record_id": a.get("record_id"),
                               "tone": a.get("tone", "professional")}
    ),
})

register({
    "name": "explain_records",
    "title": "Explain a set of records",
    "description": "Explain what a filtered set of records shows.",
    "arguments": [
        {"name": "model", "description": "Technical model name", "required": True},
        {"name": "domain", "description": "Odoo domain JSON (optional)", "required": False},
    ],
    "render": lambda a: (
        "Use search_records on model '%(model)s' with domain %(domain)s, then "
        "explain in plain language what the result set shows, including notable "
        "patterns or outliers." % {"model": a.get("model"), "domain": a.get("domain", "[]")}
    ),
})
