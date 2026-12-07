"""Deployment-configured local capture worker. Receives one harness request on stdin."""

import hashlib
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from pydantic import Field

from ..materials.capture import _export, _private_output
from .harness import Contract


class Preset(Contract):
    kind: str
    output: Path
    source: Path | None = None
    seconds: int = Field(default=4, ge=1, le=120)
    start_seconds: float = Field(default=0, ge=0)
    scene: str | None = None
    host_dir: str | None = None
    mounted_dir: Path | None = None


def record(preset: Preset):
    args = [sys.executable, "-m", "ai_ops.cli", "materials", "capture"]
    if preset.kind == "page" and preset.source:
        args += ["page", str(preset.source), "--seconds", str(preset.seconds)]
    elif preset.kind == "obs" and preset.scene:
        args += ["replay", "--scene", preset.scene]
        if preset.host_dir and preset.mounted_dir:
            args += ["--host-dir", preset.host_dir, "--mounted-dir", str(preset.mounted_dir)]
        elif preset.host_dir or preset.mounted_dir:
            raise ValueError("Both host and worker directories are required")
    else:
        raise ValueError("Invalid capture preset")
    args += ["--output-dir", str(preset.output)]
    proc = subprocess.run(args, text=True, capture_output=True, check=True, timeout=720)
    return json.loads(proc.stdout)


def capture(preset: Preset):
    if preset.kind == "trim" and preset.source:
        output = _private_output(preset.output)
        with tempfile.TemporaryDirectory() as tmp:
            clip = Path(tmp) / "selection.mkv"
            subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-ss", str(preset.start_seconds),
                            "-i", str(preset.source), "-t", str(preset.seconds), "-map", "0:v:0",
                            "-map", "0:a:0?", "-c:v", "ffv1", "-c:a", "pcm_s16le", str(clip)],
                           capture_output=True, check=True, timeout=600)
            artifact = _export(clip, output)
    else:
        artifact = record(preset)
    path = Path(artifact["artifact"]).resolve(strict=True)
    if not path.is_relative_to(preset.output.resolve(strict=True)):
        raise ValueError("Unexpected artifact path")
    decoded = subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-xerror", "-i", str(path),
                              "-map", "0:v", "-map", "0:a?", "-f", "null", "-"],
                             capture_output=True, check=True, timeout=600)
    streams = re.findall(rb"Stream #0:\d+(?:\[[^\]]*\])?(?:\(\w+\))?: (Audio|Video):",
                         decoded.stderr.partition(b"Stream mapping:")[0])
    if b"Video" not in streams or artifact["duration_seconds"] <= 0:
        raise ValueError("Missing or undecodable video")
    with path.open("rb") as file:
        digest = hashlib.file_digest(file, "sha256").hexdigest()
    return {**artifact, "receipt": digest, "source": str(preset.source or preset.scene),
            "method": preset.kind, "decoded": True, "tracks": [s.decode() for s in streams],
            "start_seconds": preset.start_seconds,
            "end_seconds": preset.start_seconds + artifact["duration_seconds"]}


def main():
    if len(sys.argv) != 2:
        raise SystemExit("Pass the deployment-owned preset file")
    presets = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    request = json.load(sys.stdin)
    name = request["step"]["inputs"]["preset"]
    print(json.dumps(capture(Preset.model_validate(presets[name]))))


if __name__ == "__main__":
    main()
