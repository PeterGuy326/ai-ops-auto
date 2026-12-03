"""Dispatch owner-approved text once and archive the provider's observed result."""

import logging
from uuid import uuid4

from ..config import settings
from .base import IMChannel, Receipt, SendRequest, Target
from .dingtalk import DingTalk
from .feishu import Feishu
from .store import Store, display_status, timestamp
from .wecom import WeCom

_CHANNELS: dict[str, IMChannel] = {"dingtalk": DingTalk(), "feishu": Feishu(), "wecom": WeCom()}
logger = logging.getLogger(__name__)


class SendConflict(ValueError):
    pass


def targets() -> list[Target]:
    """Ambiguous aliases are unavailable until the owner fixes the configuration."""
    by_name: dict[tuple[str, str], list[Target]] = {}
    for target in settings.im_targets:
        by_name.setdefault((target.channel, target.name), []).append(target)
    return [matches[0] for matches in by_name.values() if len(matches) == 1]


def options() -> list[dict]:
    selected = targets()
    return [
        {"channel": name, "configured": backend.configured(),
         "targets": [target.name for target in selected if target.channel == name]}
        for name, backend in _CHANNELS.items()
    ]


def send(request: SendRequest, principal: str, store: Store) -> dict:
    request_id = str(request.request_id or uuid4())
    target = next((t for t in targets() if (t.channel, t.name) == (request.channel, request.to)), None)
    row = {
        "id": request_id, "channel": request.channel, "peer": request.to,
        "direction": "out", "text": request.text, "sent_at": timestamp(),
        "context_tag": request.context_tag, "principal": principal,
        "status": "pending", "code": "receipt_pending", "platform_id": None,
        "details": {"target": target.recipient, "target_kind": target.kind} if target else {},
    }
    previous, reserved = store.reserve(row)
    if not reserved:
        requested = ("channel", "peer", "direction", "text", "context_tag", "principal")
        if any(previous[key] != row[key] for key in requested):
            raise SendConflict("request_id was already used")
        return display_status(previous)

    backend = _CHANNELS[request.channel]
    if not backend.configured():
        receipt = Receipt("not_configured", "channel_not_configured")
    elif target is None:
        receipt = Receipt("not_authorized", "target_not_allowlisted")
    else:
        try:
            receipt = backend.send(target, request.text, request_id)
        except Exception:
            logger.warning("IM provider stopped without a receipt for operation %s", request_id)
            receipt = Receipt("unknown", "provider_error")
    return store.finish(request_id, receipt)
