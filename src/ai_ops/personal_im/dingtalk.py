"""DWS personal chat shortcuts, using an explicitly configured profile."""

import shutil

from ..config import settings
from .base import Receipt, Target
from .transport import command, identifier

_AUTH_ERRORS = {
    "unauthorized", "forbidden", "not_authenticated", "auth_required",
    "authentication_required", "token_expired", "permission_denied", "confirmation_required",
}
_REJECTIONS = {
    "invalid_argument", "target_not_found", "ambiguous_target", "no_match", "multiple_matches",
    "invalid_params", "business_error",
}


class DingTalk:
    def configured(self) -> bool:
        return bool(settings.im_dingtalk_profile and shutil.which("dws"))

    def send(self, target: Target, text: str, request_id: str) -> Receipt:
        group = target.kind == "group"
        profile = "--profile=" + settings.im_dingtalk_profile
        result = command([
            "dws", "chat", "+send-to-group" if group else "+dm",
            ("--group=" if group else "--to=") + target.recipient,
            "--content=" + text, profile,
            "--format", "json", "--yes",
        ])
        if isinstance(result, Receipt):
            return result
        exit_code, payload = result
        details = payload.get("result") or payload.get("data") or {}
        error = payload.get("error") or {}
        error = error if isinstance(error, dict) else {}
        code = str(error.get("code") or payload.get("code") or payload.get("errorCode") or "").lower()
        if code in _AUTH_ERRORS:
            return Receipt("not_authorized", "dws_authorization_required")
        if code in _REJECTIONS:
            return Receipt("failed", "dws_rejected")
        if exit_code == 0 and payload.get("ok") is not False and payload.get("success") is not False and isinstance(details, dict):
            message_id = identifier(details.get("openMessageId") or details.get("messageId"))
            if message_id:
                return Receipt("sent", "dws_message_receipt", message_id)
            task_id = identifier(details.get("openTaskId"))
            if task_id:
                return self.query_delivery(task_id, profile)
        return Receipt("unknown", "dws_no_message_receipt")

    def query_delivery(self, task_id: str, profile: str) -> Receipt:
        result = command([
            "dws", "chat", "+messages-query-send-status",
            "--open-task-id=" + task_id, profile, "--format", "json",
        ])
        if not isinstance(result, Receipt):
            exit_code, payload = result
            data = payload.get("data") or payload.get("result") or {}
            if (exit_code == 0 and payload.get("ok") is not False
                    and payload.get("success") is not False and isinstance(data, dict)):
                status = str(data.get("sendStatus", "")).lower()
                if status in {"failed", "fail"}:
                    return Receipt("failed", "dws_delivery_failed", task_id)
                message_id = identifier(data.get("openMessageId") or data.get("messageId"))
                if message_id:
                    return Receipt("sent", "dws_message_receipt", message_id)
        return Receipt("unknown", "dws_task_without_message_receipt", task_id)
