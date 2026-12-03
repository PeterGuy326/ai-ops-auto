"""Owner sends use the authorized user profile of the official Feishu CLI."""

import shutil

from ..config import settings
from ..notify.lark_cli import message_args
from .base import Receipt, Target
from .transport import command, identifier


class Feishu:
    def configured(self) -> bool:
        return bool(settings.im_feishu_profile and shutil.which("lark-cli"))

    def send(self, target: Target, text: str, request_id: str) -> Receipt:
        result = command([
            *message_args(target.recipient, "-", group=target.kind == "group"),
            "--profile", settings.im_feishu_profile, "--idempotency-key", request_id,
        ], text, timeout=settings.lark_cli_timeout_seconds)
        if isinstance(result, Receipt):
            return result
        exit_code, payload = result
        data = payload.get("data") or {}
        error = payload.get("error") or {}
        if isinstance(error, dict):
            error_type = error.get("type")
            code = error.get("code", payload.get("code"))
            if error_type in {"auth", "permission", "security", "scope"} or code in (
                99991663, 99991664, 99991665, 99991668, 99991672, 99991679, 230027,
            ):
                return Receipt("not_authorized", "feishu_authorization_required")
            if error_type in {"api", "validation", "business"} and isinstance(code, int) and code > 0:
                return Receipt("failed", "feishu_rejected")
        if exit_code == 0 and payload.get("ok") is True and isinstance(data, dict):
            message_id = identifier(data.get("message_id"))
            if message_id:
                return Receipt("sent", "feishu_message_receipt", message_id)
        return Receipt("unknown", "feishu_no_message_receipt")
