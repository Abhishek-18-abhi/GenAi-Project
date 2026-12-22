"""Resolve server-side callbacks from deployment settings, never request headers."""

import re


def deployment_origin(env):
    value = env.get("DOCUMIND_ORIGIN") or ""
    if env.get("VERCEL_ENV") == "preview":
        # Never inherit a production callback when production settings are copied.
        value = "https://" + env.get("VERCEL_URL", "")
    elif not value:
        value = "https://" + (
            env.get("VERCEL_PROJECT_PRODUCTION_URL") or env.get("VERCEL_URL", "")
        )
    if not re.fullmatch(r"https://[a-zA-Z0-9][a-zA-Z0-9.-]*[a-zA-Z0-9]/?", value):
        raise RuntimeError("Configure a trusted HTTPS deployment origin")
    return value.rstrip("/").lower()
