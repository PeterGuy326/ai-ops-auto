"""百度网盘凭证：AppKey / SecretKey 在 .env，token 在本机 0600 文件。

目录授权的两个硬约束（官方文档 2026-11-30）：

1. **refresh_token 单次有效**：刷新成功后必须用新值覆盖旧值，且**先落盘再使用**。
   否则服务重启 / 并发刷新用了旧 token，会连锁触发 31045。
2. **authorized_paths 必须保存**：请求前先校验目标路径是否在授权范围内。
   目录授权的价值就是「平台只能读你勾选的目录」——不校验等于白做。

token 文件：`data/materials/.state/baidu_pan.token.json`（0600），不进 .env、不提交。
"""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

TOKEN_FILE_NAME = "baidu_pan.token.json"


@dataclass
class StoredTokens:
    refresh_token: str
    access_token: str = ""
    expires_in: int = 0
    scope: str = ""
    authorized_paths: list[str] = field(default_factory=list)
    redirect_uri: str = ""

    def to_payload(self) -> dict[str, Any]:
        return {
            "refresh_token": self.refresh_token,
            "access_token": self.access_token,
            "expires_in": self.expires_in,
            "scope": self.scope,
            "authorized_paths": self.authorized_paths,
            "redirect_uri": self.redirect_uri,
        }

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> "StoredTokens":
        return cls(
            refresh_token=str(payload.get("refresh_token") or ""),
            access_token=str(payload.get("access_token") or ""),
            expires_in=int(payload.get("expires_in") or 0),
            scope=str(payload.get("scope") or ""),
            authorized_paths=[str(p) for p in payload.get("authorized_paths") or []],
            redirect_uri=str(payload.get("redirect_uri") or ""),
        )


def token_path(state_dir: Path) -> Path:
    return state_dir / TOKEN_FILE_NAME


def load_tokens(state_dir: Path) -> StoredTokens | None:
    path = token_path(state_dir)
    if not path.exists():
        return None
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"invalid token file: {path}")
    return StoredTokens.from_payload(payload)


def load_refresh_token(state_dir: Path) -> str | None:
    tokens = load_tokens(state_dir)
    return tokens.refresh_token if tokens and tokens.refresh_token else None


def save_tokens(state_dir: Path, tokens: StoredTokens) -> Path:
    """原子写 + 0600。刷新返回的新 token **必须先走这里**再返回给调用方使用。"""

    if not tokens.refresh_token:
        raise ValueError("refusing to persist an empty refresh_token")
    path = token_path(state_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=".token-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(tokens.to_payload(), handle, ensure_ascii=False, indent=1)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(tmp_name, 0o600)
        os.replace(tmp_name, path)
    except BaseException:
        Path(tmp_name).unlink(missing_ok=True)
        raise
    return path


def save_refresh_token(
    state_dir: Path,
    refresh_token: str,
    *,
    expires_in: int = 0,
    scope: str = "",
    access_token: str = "",
    authorized_paths: list[str] | None = None,
    redirect_uri: str = "",
) -> Path:
    """兼容旧调用方；新代码请用 save_tokens。"""

    return save_tokens(
        state_dir,
        StoredTokens(
            refresh_token=refresh_token,
            access_token=access_token,
            expires_in=expires_in,
            scope=scope,
            authorized_paths=list(authorized_paths or []),
            redirect_uri=redirect_uri,
        ),
    )


def path_is_authorized(authorized_paths: list[str], path: str) -> bool:
    """请求前校验：目标路径必须落在用户勾选的授权目录内。

    没有 authorized_paths（老版本只做了设备码授权）时返回 False——
    宁可拒绝，也不能悄悄访问用户没点过头的目录。
    """

    if not authorized_paths:
        return False
    normalized = path.rstrip("/") or "/"
    for allowed in authorized_paths:
        root = allowed.rstrip("/") or "/"
        if normalized == root or normalized.startswith(root + "/"):
            return True
    return False
