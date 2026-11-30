"""百度网盘凭证：只在 `.env` 里放**不可再生**的两样（AppKey / SecretKey），
可再生的 `refresh_token` 写入本机 `data/materials/.state/baidu_pan.token.json`（0600）。

为什么 refresh_token 不写 .env：
- 走完设备码授权后它才产生，让用户手动回填 .env 既反直觉又容易粘到聊天里；
- 它等同于账号会话（SOP §3.3），单独一个 0600 文件比散落在 .env 里更容易审计。
`refresh_token` 有效期 10 年，丢了只能重新授权一次——所以每次刷新后立刻原子写回。
"""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path

TOKEN_FILE_NAME = "baidu_pan.token.json"


@dataclass
class StoredTokens:
    refresh_token: str
    expires_in: int = 0
    scope: str = ""


def token_path(state_dir: Path) -> Path:
    return state_dir / TOKEN_FILE_NAME


def load_refresh_token(state_dir: Path) -> str | None:
    path = token_path(state_dir)
    if not path.exists():
        return None
    payload = json.loads(path.read_text(encoding="utf-8"))
    token = payload.get("refresh_token")
    return str(token) if token else None


def save_refresh_token(
    state_dir: Path, refresh_token: str, *, expires_in: int = 0, scope: str = ""
) -> Path:
    if not refresh_token:
        raise ValueError("refusing to persist an empty refresh_token")
    path = token_path(state_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"refresh_token": refresh_token, "expires_in": expires_in, "scope": scope}
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=".token-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(tmp_name, 0o600)
        os.replace(tmp_name, path)
    except BaseException:
        Path(tmp_name).unlink(missing_ok=True)
        raise
    return path
