"""Normalize allowlisted counters returned by official, single-work video queries."""

import httpx


async def read_json(client: httpx.AsyncClient, url: str, *, params: dict, headers: dict) -> dict:
    try:
        response = await client.get(url, params=params, headers=headers)
        if response.status_code != 200:
            return {"_http_status": response.status_code}
        payload = response.json()
    except (httpx.HTTPError, ValueError, UnicodeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def unavailable(payload, default="incomplete"):
    code = {401: "denied", 403: "denied", 404: "not_found", 429: "limited"}.get(
        payload.get("_http_status"), default
    )
    return {"skipped": True, "reason_code": code}


def work_counts(counters: dict, names: dict, *, source: str, post_id: str, period="current"):
    result = {}
    for field, platform_field in names.items():
        value = counters.get(platform_field) if platform_field else None
        if isinstance(value, str) and value.isascii() and value.isdigit() and len(value) < 11:
            value = int(value)
        if value is not None and (type(value) is not int or not 0 <= value <= 2_147_483_647):
            return {"skipped": True}
        result[field] = value
    if result["views"] is None:
        return {"skipped": True}
    result["raw"] = {"source": source, "post_id": post_id, "reporting_period": period}
    return result
