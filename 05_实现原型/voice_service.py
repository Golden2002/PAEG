"""TTS via a private local Mandarin synthesizer or Edge, plus the existing STT adapter."""
from __future__ import annotations

import asyncio
import hashlib
import logging
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import threading
import time
from typing import Optional
from urllib.parse import quote

logger = logging.getLogger(__name__)

try:
    import edge_tts
    EDGE_TTS_OK = True
except ImportError:
    EDGE_TTS_OK = False

_BASE_DIR = Path(__file__).resolve().parent
_VOICE_DIR = _BASE_DIR / "uploads" / "voice"
_LOCKS = [threading.Lock() for _ in range(32)]
_MAX_MP3 = 16 * 1024 * 1024


def _local_tts() -> bool:
    # Local LLM mode cannot silently disclose text to a cloud voice provider.
    return any(os.getenv(k, "").strip().lower() == "local"
               for k in ("PAEG_TTS_PROVIDER", "PAEG_LLM_PROVIDER"))


def voice_available() -> bool:
    if _local_tts():
        return bool(shutil.which("espeak-ng") and shutil.which("ffmpeg"))
    return EDGE_TTS_OK


def _voice_path(learner_id: str, text_hash: str) -> Path:
    uid = str(learner_id)
    if (not re.fullmatch(r"[\w-]{1,64}", uid)
            or not re.fullmatch(r"[a-f0-9]{32}", text_hash)):
        raise ValueError("语音文件标识无效")
    folder = _VOICE_DIR / uid
    path = folder / (text_hash + ".mp3")
    if any(p.is_symlink() for p in (_VOICE_DIR.parent, _VOICE_DIR, folder, path)):
        raise ValueError("不支持链接路径")
    return path


def _digest(path: Path) -> str:
    """Check for a real MPEG Layer III frame after an optional ID3v2 tag."""
    if path.is_symlink() or not path.is_file() or not 128 <= path.stat().st_size <= _MAX_MP3:
        return ""
    data = path.read_bytes()
    offset = 0
    if data[:3] == b"ID3":
        offset = 10 + sum((v & 127) << shift for v, shift in zip(data[6:10], (21, 14, 7, 0)))
    if offset + 100 > len(data) or data[offset] != 255 or data[offset+1] & 0xE6 != 0xE2:
        return ""
    return hashlib.sha256(data).hexdigest()


def _speak_local(text: str, dest: Path):
    synth, encoder = shutil.which("espeak-ng"), shutil.which("ffmpeg")
    if not synth or not encoder:
        raise RuntimeError("缺少本机语音组件")
    # No user-controlled command arguments, SSML, URL inputs or shell. Temporary
    # PCM is private and discarded even on process timeout.
    with tempfile.TemporaryFile() as pcm:
        subprocess.run([synth, "-v", "cmn", "-s", "165", "-b", "1", "--stdin", "--stdout"],
                       input=text.encode("utf-8"), stdout=pcm, stderr=subprocess.DEVNULL,
                       check=True, timeout=12)
        pcm.seek(0)
        with dest.open("wb") as mp3:
            subprocess.run([encoder, "-nostdin", "-loglevel", "error", "-protocol_whitelist", "pipe",
                            "-f", "wav", "-i", "pipe:0", "-t", "900", "-ac", "1", "-ar", "24000",
                            "-codec:a", "libmp3lame", "-b:a", "64k", "-f", "mp3", "pipe:1"],
                           stdin=pcm, stdout=mp3, stderr=subprocess.DEVNULL,
                           check=True, timeout=25)


def _speak_edge(text: str, voice: str, dest: Path):
    async def generate():
        await asyncio.wait_for(edge_tts.Communicate(text, voice).save(str(dest)), timeout=20)

    for attempt in range(3):
        try:
            asyncio.run(generate())
            return
        except Exception:
            if attempt == 2:
                raise
            time.sleep(1 << attempt)


def tts_synthesize(text: str, voice: str = "zh-CN-XiaoxiaoNeural",
                   learner_id: str = "anon") -> Optional[str]:
    """Return an MP3 URL. Both local selectors fail closed without Edge fallback."""
    if not isinstance(text, str) or not text.strip() or len(text) > 2000 or "\x00" in text:
        return None
    local = _local_tts()
    if not voice_available():
        return None
    try:
        provider = "espeak-ng:cmn:165" if local else "edge:" + voice
        key = hashlib.sha256((provider + "\0" + text).encode()).hexdigest()[:32]
        path = _voice_path(learner_id, key)
        url = f"/uploads/voice/{quote(str(learner_id), safe='')}/{key}.mp3"
        checksum = path.with_suffix(".sha256")
        with _LOCKS[int(key[:2], 16) % len(_LOCKS)]:
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            if (not checksum.is_symlink() and checksum.is_file() and checksum.stat().st_size == 64
                    and _digest(path) == checksum.read_text(encoding="ascii", errors="replace")):
                return url
            with tempfile.TemporaryDirectory(prefix=".tts-", dir=path.parent) as tmp:
                pending = Path(tmp) / "speech.mp3"
                pending.touch(mode=0o600)
                if local:
                    _speak_local(text, pending)
                else:
                    _speak_edge(text, voice, pending)
                digest = _digest(pending)
                if not digest:
                    return None
                stamp = Path(tmp) / "digest"
                stamp.write_text(digest, encoding="ascii")
                os.replace(pending, path)
                os.replace(stamp, checksum)
            return url
    except Exception as exc:
        logger.warning("语音生成未完成 (%s)", type(exc).__name__)
        return None


# ============ STT (v0.38) ============
# Faster-whisper local transcription (replaces Web Speech API blocked in CN)
# Model: Systran/faster-whisper-small (int8, CPU, ~460MB)
# Cache: ~/.cache/huggingface (default)
# Download: HF_ENDPOINT=https://hf-mirror.com HF_HUB_DISABLE_XET=1
# Lazy-loaded on first /api/voice/stt call

import tempfile as _tempfile

try:
    from faster_whisper import WhisperModel
    FASTER_WHISPER_OK = True
except ImportError:
    FASTER_WHISPER_OK = False
    WhisperModel = None  # type: ignore

_WHISPER_MODEL_ID = os.environ.get("PAEG_WHISPER_MODEL", "Systran/faster-whisper-small")
_WHISPER_DEVICE = os.environ.get("PAEG_WHISPER_DEVICE", "cpu")
_WHISPER_COMPUTE_TYPE = os.environ.get("PAEG_WHISPER_COMPUTE_TYPE", "int8")
_WHISPER_LANGUAGE = os.environ.get("PAEG_WHISPER_LANG", "zh")
_WHISPER_BEAM_SIZE = int(os.environ.get("PAEG_WHISPER_BEAM", "5"))
# Teaching-vocabulary prompt (default; override via env PAEG_WHISPER_PROMPT)
_WHISPER_INITIAL_PROMPT = os.environ.get("PAEG_WHISPER_PROMPT", "以下是普通话教学场景。")
_whisper_model = None  # lazy singleton
_whisper_loading = False  # guard against concurrent loads

def _load_whisper_model():
    """Lazy-load Whisper model. Raises on failure."""
    global _whisper_model, _whisper_loading
    if _whisper_model is not None:
        return _whisper_model
    if not FASTER_WHISPER_OK:
        raise RuntimeError("faster-whisper not installed")
    # Resolve local snapshot dir to skip hub metadata fetch (offline-friendly)
    _model_path = _WHISPER_MODEL_ID  # default: use repo_id (faster-whisper will download)
    try:
        from huggingface_hub import scan_cache_dir
        _info = scan_cache_dir(cache_dir=os.path.expanduser("~/.cache/huggingface"))
        for _repo in _info.repos:
            if _repo.repo_id == _WHISPER_MODEL_ID:
                _model_path = list(_repo.revisions)[0].snapshot_path
                break
        if not os.path.isdir(_model_path):
            _model_path = _WHISPER_MODEL_ID
    except Exception as _e:
        logger.warning("[stt] scan_cache_dir failed: %s, fallback to repo_id", _e)
        _model_path = _WHISPER_MODEL_ID
    _whisper_loading = True
    try:
        import time as _time
        _t0 = _time.time()
        logger.info("[stt] loading model=%s device=%s compute=%s", _model_path, _WHISPER_DEVICE, _WHISPER_COMPUTE_TYPE)
        _m = WhisperModel(str(_model_path), device=_WHISPER_DEVICE, compute_type=_WHISPER_COMPUTE_TYPE)
        logger.info("[stt] model loaded in %.1fs", _time.time() - _t0)
        _whisper_model = _m
        return _m
    finally:
        _whisper_loading = False

def _get_whisper_model():
    """Get cached model or None if loading/failed."""
    global _whisper_model
    if _whisper_model is not None:
        return _whisper_model
    if _whisper_loading:
        return None
    try:
        return _load_whisper_model()
    except Exception as e:
        logger.exception("[stt] load failed: %s", e)
        return None

def transcribe_audio(audio_bytes, suffix=".wav"):
    """Real STT: faster-whisper local transcription.
    audio_bytes: raw audio (MediaRecorder blob or file upload).
    suffix: extension for ffmpeg decode probe (.wav/.webm/.ogg/.mp3).
    Returns transcribed text (str) or None on failure."""
    if not audio_bytes:
        return None
    _model = _get_whisper_model()
    if _model is None:
        return None
    if not suffix.startswith("."):
        suffix = "." + suffix
    _tmp_path = None
    try:
        with _tempfile.NamedTemporaryFile(prefix="paeg_stt_", suffix=suffix, delete=False) as _tf:
            _tf.write(audio_bytes)
            _tmp_path = _tf.name
        _segments, _info = _model.transcribe(
            _tmp_path,
            language=_WHISPER_LANGUAGE,
            beam_size=_WHISPER_BEAM_SIZE,
            vad_filter=True,
            initial_prompt=_WHISPER_INITIAL_PROMPT,
        )
        _parts = []
        for _seg in _segments:
            _t = (_seg.text or "").strip()
            if _t:
                _parts.append(_t)
        _text = " ".join(_parts).strip()
        logger.info("[stt] lang=%s prob=%.2f text_len=%d",
                    getattr(_info, "language", "?"),
                    getattr(_info, "language_probability", 0.0),
                    len(_text))
        return _text or None
    except Exception as e:
        logger.exception("[stt] transcribe failed: %s", e)
        return None
    finally:
        if _tmp_path:
            try:
                os.unlink(_tmp_path)
            except Exception:
                pass

def stt_transcribe(audio_bytes, lang="zh-CN"):
    """STT contract shim (backward compatible).
    Returns {ok: bool, text: str, error?: str}"""
    if not audio_bytes:
        return {"ok": False, "error": "空音频", "text": ""}
    _text = transcribe_audio(audio_bytes, suffix=".wav")
    if _text is None:
        return {"ok": False, "error": "语音识别失败", "text": ""}
    return {"ok": True, "text": _text, "lang": lang}

def stt_available():
    """STT package available (model lazy-loaded on first call)."""
    return FASTER_WHISPER_OK

def stt_ready():
    """STT model already loaded into memory."""
    return _whisper_model is not None

