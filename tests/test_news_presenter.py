from array import array
import math

from ai_ops.news import presenter


def test_mouth_rests_in_silence_and_changes_with_voice():
    step = presenter.SAMPLE_RATE // presenter.FPS
    pcm = array("h")
    for amplitude, frequency in [(0, 100), (3000, 160), (12000, 160), (5000, 3000), (0, 100)]:
        pcm.extend(
            round(amplitude * math.sin(2 * math.pi * i * frequency / presenter.SAMPLE_RATE))
            for i in range(step)
        )
    shapes = [mouth for mouth, _ in presenter.speech_frames(pcm.tobytes())]
    assert shapes == ["rest", "round", "open", "wide", "rest"]


def test_retry_reuses_completed_video(tmp_path):
    (tmp_path / "briefing.mp4").write_bytes(b"original")
    output = tmp_path / "presenter.mp4"
    assert not presenter.current(tmp_path)
    output.write_bytes(b"finished")
    assert presenter.render(tmp_path) == output
    assert output.read_bytes() == b"finished"
