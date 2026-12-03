"""WeCom official self-built application sends to an explicitly authorized member."""

import httpx

from ..config import settings
from ..observability.structured_logging import cap_httpx_logger
from .base import Receipt, Target
from .transport import identifier

_BASE = "https://qyapi.weixin.qq.com/cgi-bin"
_AUTH_ERRORS = {40001, 40013, 40014, 41001, 42001, 48001, 60011, 60020}


class WeCom:
    def configured(self) -> bool:
        return bool(settings.wecom_corp_id and settings.wecom_agent_id > 0
                    and settings.wecom_secret.get_secret_value())

    def send(self, target: Target, text: str, request_id: str) -> Receipt:
        cap_httpx_logger()
        with httpx.Client(timeout=15, trust_env=False) as client:
            try:
                token = client.get(f"{_BASE}/gettoken", params={
                    "corpid": settings.wecom_corp_id,
                    "corpsecret": settings.wecom_secret.get_secret_value(),
                }).json()
            except (httpx.HTTPError, ValueError):
                return Receipt("failed", "wecom_token_exchange_failed")
            if (
                not isinstance(token, dict) or token.get("errcode") != 0
                or not isinstance(token.get("access_token"), str) or not token["access_token"]
            ):
                return Receipt("not_authorized", "wecom_token_unavailable")
            try:
                response = client.post(f"{_BASE}/message/send", params={
                    "access_token": token["access_token"],
                }, json={
                    "touser": target.recipient, "agentid": settings.wecom_agent_id,
                    "msgtype": "text", "text": {"content": text}, "safe": 0,
                })
                data = response.json()
            except (httpx.HTTPError, ValueError):
                return Receipt("unknown", "wecom_no_message_receipt")
        if not isinstance(data, dict):
            return Receipt("unknown", "wecom_no_message_receipt")
        code = data.get("errcode")
        if type(code) is int and code in _AUTH_ERRORS:
            return Receipt("not_authorized", "wecom_authorization_required")
        if type(code) is int and code > 0:
            return Receipt("failed", "wecom_rejected")
        if code == 0:
            if any(data.get(k) for k in ("invaliduser", "unlicenseduser", "invalidparty", "invalidtag")):
                return Receipt("failed", "wecom_recipient_rejected")
            message_id = identifier(data.get("msgid"))
            if response.is_success and message_id:
                return Receipt("sent", "wecom_message_receipt", message_id)
        return Receipt("unknown", "wecom_no_message_receipt")
