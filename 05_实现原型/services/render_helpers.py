"""Shared media utilities without dependencies on legacy generation pipelines."""
import os
import shutil
import subprocess
import tempfile
from typing import Optional

def _extract_error_tail(error: str, n: int = 10) -> str:
    """RITL：只取渲染错误最后 N 行 traceback（ManimTrainer 论文验证 N=10 最优）。"""
    if not error:
        return "NONE"
    lines = str(error).splitlines()
    return "\n".join(lines[-n:]) if len(lines) > n else str(error)

def _classify_error(error: str) -> str:
    """错误签名分类（决定修复策略）：
    - syntax/import/API → 代码级（L1 修复）
    - latex/tex → LaTeX 降级
    - timeouts/resource → 渲染环境
    """
    e = str(error).lower()
    if any(k in e for k in ("syntaxerror", "indentationerror", "nameerror",
                            "attributeerror", "typeerror", "importerror")):
        return "code_api"
    if any(k in e for k in ("latex", "tex", "dvi", "missing package")):
        return "latex"
    if any(k in e for k in ("timeout", "out of memory", "killed", "segmentation")):
        return "resource"
    return "generic"

def tts_mux(manim_video: str, narration: str, out_path: Optional[str] = None,
            voice: str = "zh-CN-XiaoxiaoNeural") -> Optional[str]:
    """Audio-First TTS 同步：edge-tts 生成旁白 MP3 → ffmpeg mux 到 Manim 视频。

    Args:
        manim_video: Manim 渲染的 mp4 路径
        narration: 旁白文本（中文）
        out_path: 输出 mp4 路径（None → 覆盖原视频旁）
        voice: edge-tts 音色

    Returns: 合成后 mp4 路径；失败返回 None（不阻塞原视频）。
    """
    if not manim_video or not os.path.isfile(manim_video):
        return None
    try:
        import asyncio
        import edge_tts
    except Exception:
        return None

    tmp_dir = tempfile.mkdtemp(prefix="paeg_tts_")
    audio_path = os.path.join(tmp_dir, "narration.mp3")
    try:
        async def _synth():
            comm = edge_tts.Communicate(str(narration)[:1000], voice)
            await comm.save(audio_path)

        asyncio.run(_synth())
        if not os.path.isfile(audio_path):
            return None
        # ffmpeg mux
        out = out_path or (manim_video.replace(".mp4", "_tts.mp4"))
        cmd = ["ffmpeg", "-y", "-i", manim_video, "-i", audio_path,
               "-c:v", "copy", "-c:a", "aac", "-shortest", out]
        subprocess.run(cmd, capture_output=True, timeout=120, check=True)
        return out if os.path.isfile(out) else None
    except Exception:
        return None
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
