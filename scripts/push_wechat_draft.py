"""Save one approved WeChat package and keep a local receipt for reconciliation."""

import argparse
import json
import os
from pathlib import Path
import tempfile

from ai_ops.publishers.easel_draft import prepare, run
from ai_ops.publishers.easel_wechat import draft_result


def push(package, receipt, profile_base, headed, *, account):
    data = json.loads((package / "draft.json").read_text(encoding="utf-8"))
    if data["cover"] not in {"cover.png", "cover.jpg", "cover.jpeg"}:
        raise ValueError("草稿包封面文件名无效")
    args = argparse.Namespace(title=data["title"], digest=data["digest"], expected_images=data["images_expected"],
                              html=package / "draft.html", cover=package / data["cover"],
                              profile_base=profile_base, headed=headed, account=account)
    bundle = prepare(args.title, args.digest, args.html, args.cover, args.expected_images)
    if data.get("assets_expected") != len(bundle.images):
        raise ValueError("草稿包独立素材数不符")
    # Reserve before opening the browser. A crash leaves a marker that prevents silent resubmission.
    fd = os.open(receipt, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as file:
        file.write('{"stage":"draft_save_unknown","write_started":true}\n')
        file.flush()
        os.fsync(file.fileno())
    try:
        result = draft_result(run(args), args.expected_images)
    except Exception:
        result = draft_result(None, args.expected_images)
    evidence = {**result.raw_response, "draft_id": result.platform_post_id}
    with tempfile.NamedTemporaryFile(mode="w", dir=receipt.parent, delete=False, encoding="utf-8") as file:
        temp = Path(file.name)
        json.dump(evidence, file, ensure_ascii=False)
        file.flush()
        os.fsync(file.fileno())
    try:
        temp.replace(receipt)
    finally:
        temp.unlink(missing_ok=True)
    return evidence


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=Path)
    parser.add_argument("--receipt", type=Path, required=True)
    parser.add_argument("--profile-base", required=True, help="Easel browser profile base for the approved account")
    parser.add_argument("--account", required=True, help="exact WeChat account name shown in its dashboard")
    parser.add_argument("--headed", action="store_true")
    parser.add_argument("--confirm-draft", action="store_true", required=True)
    args = parser.parse_args()
    try:
        evidence = push(args.package, args.receipt, args.profile_base, args.headed, account=args.account)
    except (KeyError, OSError, TypeError, ValueError):
        parser.exit(1, "草稿包或回执路径无效。若回执已存在，请先核对原提交。\n")
    print(json.dumps(evidence, ensure_ascii=False))
    raise SystemExit(0 if evidence["stage"] == "draft_only" else 1)
