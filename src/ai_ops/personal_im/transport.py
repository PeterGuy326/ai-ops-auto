"""Parse CLI output without persisting provider diagnostics or message text."""

import json
import shutil
import subprocess

from ..runtime.browser_engine import build_subprocess_env
from .base import Receipt


def command(argv: list[str], text: str | None = None, *, timeout: int = 20) -> tuple[int, dict] | Receipt:
    binary = shutil.which(argv[0])
    if not binary:
        return Receipt("not_configured", "cli_missing")
    try:
        process = subprocess.run(
            [binary, *argv[1:]], input=text if text is not None else "",
            capture_output=True, text=True, encoding="utf-8", check=False,
            timeout=timeout, env=build_subprocess_env(include_configured_proxy=False),
        )
    except FileNotFoundError:
        return Receipt("not_configured", "cli_missing")
    except subprocess.TimeoutExpired:
        return Receipt("unknown", "provider_timeout")
    except OSError:
        return Receipt("failed", "cli_start_failed")
    try:
        data = json.loads(process.stdout)
    except (ValueError, TypeError):
        return Receipt("unknown", "no_structured_receipt")
    if not isinstance(data, dict):
        return Receipt("unknown", "no_structured_receipt")
    return process.returncode, data


def identifier(value: object) -> str | None:
    if isinstance(value, str) and 0 < len(value) <= 256 and not any(c.isspace() for c in value):
        return value
    return None
