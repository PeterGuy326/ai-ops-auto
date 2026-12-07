"""typer 子组 — `ai-ops materials auth / status / list / sync`。

每一步都对应 SOP（docs/topics/百度网盘素材同步-SOP.md）的一个小节，
命令的 stdout 是给人看的，加 `--json` 给脚本看。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import typer

from . import credentials, library
from .baidu_pan import (
    BaiduPanAuthError,
    BaiduPanClient,
    BaiduPanError,
    RateLimited,
    select_quota,
)
from .capture import capture_app
from .layout import Layout
from .state import MaterialState
from .sync import DEFAULT_MATERIAL_ROOT, SyncConfig, sync_materials

materials_app = typer.Typer(help="素材采集、录制与同步")
materials_app.add_typer(capture_app, name="capture")


def _failexit(message: str, code: int = 2) -> SystemExit:
    """配置类错误：一行说清 + 去哪解决。不打 Usage，不抛栈。

    返回 SystemExit 而不是 typer.Exit：在 `_client()` 这种被命令体调用的辅助函数里
    raise typer.Exit 会被 click 包成 'Invalid value' + 一整页 Usage 帮助，噪音盖住结论。
    """

    typer.echo(f"错误：{message}", err=True)
    return SystemExit(code)


def _env_or(value: Any, fallback: str) -> str:
    return str(value or fallback or "").strip()


def _settings():
    from ..config import settings

    return settings


def _client(settings, *, need_uid: bool) -> BaiduPanClient:
    app_key = _env_or(getattr(settings, "baidu_pan_app_key", ""), "")
    secret_key = _env_or(getattr(settings, "baidu_pan_secret_key", ""), "")
    if not app_key or not secret_key:
        raise _failexit(
            "缺少 BAIDU_PAN_APP_KEY / BAIDU_PAN_SECRET_KEY（百度网盘开放平台控制台 → 我的应用）"
        )
    state_dir = _state_dir(settings)
    stored = credentials.load_tokens(state_dir)
    if not stored or not stored.refresh_token:
        raise _failexit("还没有授权：先跑 `ai-ops materials auth` 在浏览器勾选目录，再回来")
    if not stored.authorized_paths:
        raise _failexit(
            "token 里没有 authorized_paths：这是旧设备码授权，读不到 /ai-ops-auto。"
            "请重跑 `ai-ops materials auth`，在授权页勾选「指定目录授权」→ /ai-ops-auto"
        )
    client = BaiduPanClient(
        app_key=app_key,
        secret_key=secret_key,
        app_id=_env_or(getattr(settings, "baidu_pan_app_id", ""), app_key),
        user_id=_env_or(getattr(settings, "baidu_pan_uid", ""), ""),
        authorized_paths=stored.authorized_paths,
    )
    tokens = client.refresh(stored.refresh_token)
    # 官方：refresh_token 单次有效，新值必须**先落盘**再使用；
    # authorized_paths 继承不变，跟着一起写回，别丢。
    credentials.save_tokens(
        state_dir,
        credentials.StoredTokens(
            refresh_token=tokens.refresh_token or stored.refresh_token,
            access_token=tokens.access_token,
            expires_in=tokens.expires_in,
            scope=tokens.scope,
            authorized_paths=tokens.authorized_paths or stored.authorized_paths,
            redirect_uri=stored.redirect_uri,
        ),
    )
    if need_uid and not client.user_id:
        raise _failexit("缺少 BAIDU_PAN_UID：下载接口必填 user_id（见 SOP §2.3）")
    return client


def _layout(settings) -> Layout:
    materials_dir = Path(_env_or(getattr(settings, "data_dir", "./data"), "./data")) / "materials"
    root = _env_or(getattr(settings, "baidu_pan_material_root", ""), DEFAULT_MATERIAL_ROOT)
    return Layout(pan_root=root, local_root=materials_dir)


STATE_FILE = "state.json"


def _state_dir(settings) -> Path:
    return _layout(settings).local_root / ".state"


def _load_state(settings) -> MaterialState:
    """**唯一**的状态读取入口。

    以前 sync / status / vlog 各自拼 `.state/state.json` 或 `.state/records.json`，
    一旦有不一致，vlog 就会读到空库、剪出零素材还不报错。
    """

    return MaterialState.load(_state_dir(settings) / STATE_FILE)


def _source_dirs(settings) -> list[str]:
    raw = _env_or(getattr(settings, "baidu_pan_source_dirs", ""), "")
    dirs = [part.strip() for part in raw.split(",") if part.strip()]
    # 没配就用布局里约定的 inbox 子目录，而不是「不跑」——少一个手写错的机会。
    return dirs or _layout(settings).pan_sync_dirs


def _emit(payload: dict[str, Any], as_json: bool) -> None:
    if as_json:
        typer.echo(json.dumps(payload, ensure_ascii=False, indent=2))


@materials_app.command("auth")
def cmd_auth(
    code: str = typer.Option(
        "", "--code", help="粘贴回调地址里的 code（或整段 URL）；不给则先打印授权链接"
    ),
    as_json: bool = typer.Option(False, "--json", help="输出 JSON"),
):
    """目录授权：打印带 show_dir=1 的链接 → 浏览器勾选目录 → 把 code 贴回来。

    为什么不用设备码模式：2026-06-03 后创建的应用，download 只认 /apps/{appname}；
    要读 /ai-ops-auto 就必须在授权页勾选目录，只有目录授权模式有这个界面。
    """

    settings = _settings()
    app_key = _env_or(getattr(settings, "baidu_pan_app_key", ""), "")
    secret_key = _env_or(getattr(settings, "baidu_pan_secret_key", ""), "")
    redirect_uri = _env_or(getattr(settings, "baidu_pan_redirect_uri", ""), "")
    if not app_key or not secret_key:
        raise _failexit("缺少 BAIDU_PAN_APP_KEY / BAIDU_PAN_SECRET_KEY，先写进 .env")

    client = BaiduPanClient(app_key=app_key, secret_key=secret_key)
    state_dir = _state_dir(settings)

    if not code:
        url = client.build_authorize_url(redirect_uri=redirect_uri)
        if as_json:
            _emit(
                {
                    "authorize_url": url,
                    "show_dir": True,
                    "redirect_uri": redirect_uri,
                    "next": "在浏览器打开→勾选「指定目录授权」→选 /ai-ops-auto →确认→把地址栏 URL 用 --code 贴回来",
                },
                True,
            )
            return
        typer.echo("1) 复制下面的链接，用浏览器打开：")
        typer.echo(f"   {url}")
        typer.echo("")
        typer.echo("2) 在授权页选择「指定目录授权」，勾选 /ai-ops-auto，点「确认授权」")
        typer.echo("   （不要选全盘授权——那会把整个网盘都交给平台，违背最小权限）")
        typer.echo("")
        typer.echo("3) 浏览器跳走后，把地址栏的完整 URL（或只有 code= 那一段）贴回来：")
        typer.echo('   ai-ops materials auth --code "粘贴这里"')
        return

    extracted = client.code_from_callback(code)
    try:
        tokens = client.exchange_code(extracted, redirect_uri=redirect_uri)
    except BaiduPanAuthError as exc:
        raise _failexit(f"换取 token 失败：{exc} （code 10 分钟过期且只能用一次）", 1)

    path = credentials.save_tokens(
        state_dir,
        credentials.StoredTokens(
            refresh_token=tokens.refresh_token,
            access_token=tokens.access_token,
            expires_in=tokens.expires_in,
            scope=tokens.scope,
            authorized_paths=tokens.authorized_paths,
            redirect_uri=redirect_uri,
        ),
    )
    payload = {
        "token_file": str(path),
        "authorized_paths": tokens.authorized_paths,
        "scope": tokens.scope,
    }
    if not tokens.authorized_paths:
        payload["warning"] = (
            "平台没返回 authorized_paths：可能没勾「指定目录授权」。"
            "本次授权读不到 /ai-ops-auto，请重新授权一遍。"
        )
    if as_json:
        _emit(payload, True)
    else:
        typer.echo(f"OK：token 已写入 {path}（0600，不提交、不外发）")
        typer.echo(f"授权目录：{', '.join(tokens.authorized_paths) or '（空，授权可能没选目录）'}")
        if payload.get("warning"):
            typer.echo(payload["warning"], err=True)
        typer.echo("下一步：`ai-ops materials init-dirs` 建目录，再 `materials list` 验证。")


@materials_app.command("init-dirs")
def cmd_init_dirs(
    local_only: bool = typer.Option(False, "--local-only", help="只建本地目录，不碰网盘"),
    as_json: bool = typer.Option(False, "--json", help="输出 JSON"),
):
    """建「干净空间」：网盘 /ai-ops-auto/{inbox/{photos,videos},workspace,archive} + 同名本地三层。"""

    settings = _settings()
    layout = _layout(settings)
    local_created = layout.ensure_local()

    pan_created: list[str] = []
    pan_existing: list[str] = []
    if not local_only:
        client = _client(settings, need_uid=False)
        # 自顶向下建：create 要求父目录已存在
        for directory in layout.pan_dirs_to_create:
            if client.create_folder(directory):
                pan_created.append(directory)
            else:
                pan_existing.append(directory)

    payload = {
        "pan_root": layout.pan_root,
        "pan_created": pan_created,
        "pan_existing": pan_existing,
        "local_root": str(layout.local_root.resolve()),
        "local_created": [str(p) for p in local_created],
        "pan_sync_dirs": layout.pan_sync_dirs,
    }
    if as_json:
        _emit(payload, True)
    else:
        typer.echo(layout.describe())
        if pan_created:
            typer.echo("网盘新建：" + "、".join(pan_created))
        if pan_existing:
            typer.echo("网盘已存在：" + "、".join(pan_existing))
        if local_created:
            typer.echo("本地新建：" + "、".join(str(p) for p in local_created))
        typer.echo("")
        typer.echo("下一步：把下面这些写进 .env 的 BAIDU_PAN_SOURCE_DIRS（逗号分隔）：")
        typer.echo("  " + ",".join(layout.pan_sync_dirs))
        typer.echo("然后跑 `ai-ops materials list --dry-run` 验证目录授权通没通。")


@materials_app.command("status")
def cmd_status(as_json: bool = typer.Option(False, "--json", help="输出 JSON")):
    """看本地状态：已同步条数、上次频控窗口、配额档位。"""

    settings = _settings()
    state_dir = _state_dir(settings)
    state = MaterialState.load(state_dir / STATE_FILE)
    reviewed = bool(getattr(settings, "baidu_pan_app_reviewed", False))
    quota = select_quota(reviewed=reviewed)
    payload = {
        "seen": len(state.seen_fs_ids),
        "records": len(state.records),
        "rate_limited": state.consume_reset_window(),
        "quota": {
            "reviewed": quota.reviewed,
            "requests_per_hour": quota.requests_per_hour,
            "max_users": quota.max_users,
        },
        "authorized": credentials.load_refresh_token(state_dir) is not None,
        "source_dirs": _source_dirs(settings),
        "state_dir": str(state_dir),
    }
    if as_json:
        _emit(payload, True)
        return
    typer.echo(
        f"授权状态：{'已授权' if payload['authorized'] else '未授权（先跑 materials auth）'}"
    )
    typer.echo(f"已同步：{payload['records']} 条（记录 {payload['seen']} 个 fs_id）")
    typer.echo(f"频控窗口中：{'是' if payload['rate_limited'] else '否'}")
    typer.echo(f"配额档位：{'已上线审核' if reviewed else '未上线（10 次/小时，≤10 用户）'}")
    typer.echo(
        f"同步目录：{', '.join(payload['source_dirs']) or '（空，先在 .env 配 BAIDU_PAN_SOURCE_DIRS）'}"
    )


@materials_app.command("list")
def cmd_list(
    path: str | None = typer.Option(None, "--path", help="只列这个目录（默认列全部配置目录）"),
    num: int = typer.Option(20, "--num", help="每个目录显示条数"),
    as_json: bool = typer.Option(False, "--json", help="输出 JSON"),
):
    """只列不下载——用来验证「目录授权」到底通没通（SOP §3.2）。"""

    settings = _settings()
    client = _client(settings, need_uid=False)
    directories = [path] if path else _source_dirs(settings)
    if not directories:
        typer.echo("没有要列的目录：--path 或 BAIDU_PAN_SOURCE_DIRS", err=True)
        raise typer.Exit(2)

    out: dict[str, Any] = {}
    exit_code = 0
    for directory in directories:
        entry: dict[str, Any] = {"images": [], "videos": []}
        for kind, lister in (("images", client.list_images), ("videos", client.list_videos)):
            try:
                files = list(lister(directory))
            except RateLimited as exc:
                entry[kind] = {"error": f"频控：{exc}"}
                exit_code = 3
                continue
            except BaiduPanError as exc:
                entry[kind] = {"error": f"errno={exc.errno}", "detail": str(exc)}
                if exc.is_path_denied:
                    exit_code = max(exit_code, 2)
                continue
            entry[kind] = [
                {"fs_id": f.fs_id, "path": f.path, "size": f.size, "server_ctime": f.server_ctime}
                for f in files[:num]
            ]
            entry[f"{kind}_total"] = len(files)
        out[directory] = entry

    if as_json:
        _emit(out, True)
    else:
        for directory, entry in out.items():
            typer.echo(f"== {directory}")
            for kind in ("images", "videos"):
                value = entry[kind]
                if isinstance(value, dict):
                    typer.echo(f"   {kind}: ✗ {value.get('error')} {value.get('detail', '')}")
                else:
                    typer.echo(f"   {kind}: {entry.get(f'{kind}_total', len(value))} 个")
                    for item in value[:num]:
                        typer.echo(f"     {item['size']:>12} {item['path']}")
    if exit_code:
        typer.echo(
            "提示：errno=20011 表示该目录不在应用授权范围——去控制台做「目录授权」，"
            "默认只有 /apps/{应用名}（SOP §3.2）。",
            err=True,
        )
    raise typer.Exit(exit_code)


@materials_app.command("sync")
def cmd_sync(
    dry_run: bool = typer.Option(False, "--dry-run", help="只列出要下什么，不下载"),
    as_json: bool = typer.Option(False, "--json", help="输出 JSON"),
):
    """拉增量 → 下载到 data/materials/ → 登记。只读，不动网盘。"""

    settings = _settings()
    source_dirs = _source_dirs(settings)
    if not source_dirs:
        typer.echo("没有同步目录：先在 .env 配 BAIDU_PAN_SOURCE_DIRS", err=True)
        raise typer.Exit(2)

    client = _client(settings, need_uid=not dry_run)
    materials_dir = Path(_env_or(getattr(settings, "data_dir", "./data"), "./data")) / "materials"
    state = MaterialState.load(materials_dir / ".state" / STATE_FILE)
    config = SyncConfig(source_dirs=source_dirs, materials_dir=materials_dir)

    if dry_run:
        pending: list[dict[str, Any]] = []
        for directory in source_dirs:
            try:
                files = list(client.list_images(directory)) + list(client.list_videos(directory))
            except RateLimited as exc:
                typer.echo(f"频控，本轮中止：{exc}", err=True)
                raise typer.Exit(3) from exc
            except BaiduPanError as exc:
                typer.echo(f"{directory}: errno={exc.errno}（跳过）", err=True)
                continue
            for f in files:
                if f.fs_id not in state.seen_fs_ids:
                    pending.append(
                        {
                            "fs_id": f.fs_id,
                            "path": f.path,
                            "size": f.size,
                            "server_ctime": f.server_ctime,
                        }
                    )
        if as_json:
            _emit({"dry_run": True, "pending": pending}, True)
        else:
            typer.echo(f"待下载 {len(pending)} 个：")
            for item in pending:
                typer.echo(f"  {item['size']:>12} {item['path']}")
        return

    report = sync_materials(client=client, state=state, config=config)
    if as_json:
        _emit(report.as_dict(), True)
    else:
        typer.echo(f"新增 {report.added}，跳过 {report.skipped}，失败 {report.failed}")
        if report.stopped_early:
            typer.echo("本轮提前停止（频控），10 分钟后再跑会自动续上。")
        for failure in report.failures:
            typer.echo(f"  ✗ {failure}", err=True)
        for path in report.downloaded:
            typer.echo(f"  ✓ {path}")
    if report.failed and report.added == 0:
        raise typer.Exit(1)


@materials_app.command("volumes")
def cmd_volumes(
    days: int | None = typer.Option(None, "--days", help="只看最近 N 天"),
    exif_only: bool = typer.Option(
        False, "--exif-only", help="只要真拍摄时间，排除按上传时间兜底的"
    ),
    as_json: bool = typer.Option(False, "--json", help="输出 JSON"),
):
    """按**拍摄日**把素材分成若干卷（不是按上传时间）。"""

    settings = _settings()
    state = _load_state(settings)
    volumes = library.day_volumes(state, days=days, exif_only=exif_only)
    if as_json:
        _emit({"volumes": [v.as_dict() for v in volumes]}, True)
        return
    if not volumes:
        typer.echo("没有可分组的素材（先跑 materials sync）")
        return
    for vol in volumes:
        kinds = vol.as_dict()["kinds"]
        note = f"，其中 {vol.fallback_count} 条按上传时间兜底" if vol.fallback_count else ""
        typer.echo(
            f"{vol.day.isoformat()}  {len(vol.clips):>3} 段  "
            f"照片 {kinds['image']} / 视频 {kinds['video']}{note}"
        )


@materials_app.command("vlog")
def cmd_vlog(
    day: str | None = typer.Option(None, "--day", help="只剪这一天 YYYY-MM-DD；缺省剪最近一天"),
    days: int | None = typer.Option(None, "--days", help="最近 N 天各出一支"),
    photos_only: bool = typer.Option(False, "--photos-only", help="只剪照片"),
    videos_only: bool = typer.Option(False, "--videos-only", help="只剪视频"),
    limit: int | None = typer.Option(None, "--limit", help="每卷最多用多少段"),
    title: bool = typer.Option(True, "--title/--no-title", help="是否把日期烧到画面上"),
    keep_audio: bool = typer.Option(False, "--keep-audio", help="保留源视频声音"),
    as_json: bool = typer.Option(False, "--json", help="输出 JSON"),
):
    """把一天的素材剪成一支竖屏 vlog，写到 workspace/。"""

    import datetime as _dt

    from . import library, vlog as vlog_mod

    settings = _settings()
    layout = _layout(settings)
    state = _load_state(settings)

    missing = library.missing_files(state)
    if missing:
        typer.echo(f"注意：{len(missing)} 条记录的本地文件不见了，会自动跳过", err=True)

    on = None
    if day:
        try:
            on = _dt.date.fromisoformat(day)
        except ValueError:
            raise _failexit(f"日期格式不对：{day}（要 YYYY-MM-DD）")

    volumes = library.day_volumes(state, on=on, days=days if not on else None, limit_per_day=limit)
    if on is None and not days:
        volumes = volumes[-1:]
    if not volumes:
        raise _failexit("这一天没有素材（先 materials sync，或换 --day）")

    results = []
    for vol in volumes:
        clips = [
            c
            for c in vol.clips
            if not (photos_only and c.kind != "image") and not (videos_only and c.kind != "video")
        ]
        if not clips:
            typer.echo(f"{vol.day}: 过滤后没有可用素材，跳过", err=True)
            continue
        label = vol.day.isoformat()
        try:
            result = vlog_mod.build_vlog(
                clips,
                label,
                workspace=layout.workspace,
                spec=vlog_mod.VlogSpec(keep_audio=keep_audio, title=label if title else None),
            )
        except Exception as exc:  # noqa: BLE001 - 单日失败不带走其他天
            typer.echo(f"{label}: 剪辑失败 - {exc}", err=True)
            continue
        results.append(result)
        if not as_json:
            typer.echo(
                f"{label}: {result.segments} 段 → {result.output_path}"
                + (f"（跳过 {len(result.skipped)}）" if result.skipped else "")
            )
            for note in result.skipped:
                typer.echo(f"   ✗ {note}", err=True)

    if as_json:
        _emit({"vlogs": [r.as_dict() for r in results]}, True)
    if not results:
        raise SystemExit(1)
