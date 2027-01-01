"""Offline-only checks, including an actual MP3 round trip when binaries are installed."""
from pathlib import Path
import shutil
import subprocess

import pytest
import voice_service as vs


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    monkeypatch.setattr(vs, "_VOICE_DIR", tmp_path / "voice")
    monkeypatch.setattr(vs, "_speak_edge", lambda *a:pytest.fail("禁止向云端发送文本"))
    monkeypatch.setenv("PAEG_TTS_PROVIDER", "local")
    monkeypatch.delenv("PAEG_LLM_PROVIDER", raising=False)


def test_local_mandarin_real_decode_cache_and_recovery(monkeypatch):
    if not vs.voice_available():
        pytest.skip("运行本机语音合成需安装 espeak-ng、普通话数据及 ffmpeg")
    text = "今天我们学习细胞呼吸。"
    url = vs.tts_synthesize(text, learner_id="smoke")
    assert url and url.startswith("/uploads/voice/smoke/")
    path = vs._VOICE_DIR / "smoke" / Path(url).name
    mp3 = path.read_bytes()
    pcm = subprocess.run([shutil.which("ffmpeg"), "-v", "error", "-f", "mp3",
                          "-i", "pipe:0", "-f", "s16le", "pipe:1"],
                         input=mp3, capture_output=True, timeout=10, check=True).stdout
    assert len(pcm) > 16000 and any(pcm)
    with monkeypatch.context() as ctx:
        ctx.setattr(vs, "_speak_local", lambda *a:pytest.fail("缓存命中不能重新合成"))
        assert vs.tts_synthesize(text, learner_id="smoke") == url
    path.write_bytes(mp3[:len(mp3)//2])
    assert vs.tts_synthesize(text, learner_id="smoke") == url
    assert path.stat().st_size == len(mp3)
    assert not list(path.parent.glob(".tts-*"))


@pytest.mark.parametrize("uid", ["../escape", "/root", "..", "a/b", "a\\b", " "])
def test_voice_path_rejects_unsafe_ids(uid, monkeypatch):
    monkeypatch.setattr(vs, "voice_available", lambda:True)
    monkeypatch.setattr(vs, "_speak_local", lambda *a:pytest.fail("非法路径不应启动进程"))
    assert vs.tts_synthesize("你好", learner_id=uid) is None
    assert not vs._VOICE_DIR.exists()


def test_local_llm_does_not_use_cloud_when_unavailable(monkeypatch):
    monkeypatch.setenv("PAEG_TTS_PROVIDER","edge")
    monkeypatch.setenv("PAEG_LLM_PROVIDER","LOCAL")
    monkeypatch.setattr(vs,"EDGE_TTS_OK",True)
    monkeypatch.setattr(shutil,"which",lambda name:None)
    assert not vs.voice_available()
    assert vs.tts_synthesize("本机私有内容") is None


def test_timeout_leaves_no_audio_or_transcript(monkeypatch):
    monkeypatch.setattr(shutil,"which",lambda name:name)
    def timeout(argv, **kw):
        assert "私有文本" not in " ".join(argv)
        assert kw["input"] == "私有文本".encode()
        assert kw["timeout"] > 0
        raise subprocess.TimeoutExpired(argv, kw["timeout"])
    monkeypatch.setattr(subprocess,"run",timeout)
    assert vs.tts_synthesize("私有文本") is None
    assert not list((vs._VOICE_DIR / "anon").iterdir())


def test_symlink_cannot_escape_voice_root(tmp_path, monkeypatch):
    monkeypatch.setattr(vs, "voice_available", lambda:True)
    vs._VOICE_DIR.mkdir()
    (vs._VOICE_DIR / "anon").symlink_to(tmp_path, target_is_directory=True)
    assert vs.tts_synthesize("你好") is None
    assert not list(tmp_path.glob("*.mp3"))
