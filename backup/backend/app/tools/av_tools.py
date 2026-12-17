"""Local Audio & Video Media Tools (ffprobe, ffmpeg, faster-whisper)."""

from __future__ import annotations

import asyncio
import importlib.util
import json
import shutil
import subprocess
from typing import Any
import wave

from PIL import Image
from pydantic import BaseModel, Field

from backend.app.models.agent import RiskLevel
from backend.app.tools.base import WorkspaceTool


class MediaPathArgs(BaseModel):
    path: str = Field(..., min_length=1, description="Path to audio, video, or image file")


class MediaMetadataTool(WorkspaceTool):
    name = "media_metadata"
    description = "Inspect audio/video/image technical metadata (duration, channels, dimensions, size)."
    risk_level = RiskLevel.SAFE
    category = "11 Audio & Video"
    args_schema = MediaPathArgs

    async def execute(self, path: str, **kwargs: Any) -> dict[str, Any]:
        target = self.resolve_path(path)
        if not target.is_file():
            raise FileNotFoundError(f"Media file not found: {target}")

        def _probe() -> dict[str, Any]:
            ext = target.suffix.lower()
            base: dict[str, Any] = {
                "path": str(target),
                "extension": ext,
                "size_bytes": target.stat().st_size,
            }
            if ext == ".wav":
                with wave.open(str(target), "rb") as wf:
                    frames = wf.getnframes()
                    rate = wf.getframerate()
                    base.update({
                        "media_type": "audio",
                        "channels": wf.getnchannels(),
                        "sample_width_bytes": wf.getsampwidth(),
                        "sample_rate_hz": rate,
                        "duration_seconds": round(frames / rate, 3) if rate else 0.0,
                    })
                return base
            if ext in {".png", ".jpg", ".jpeg", ".bmp", ".webp", ".gif"}:
                with Image.open(target) as img:
                    base.update({
                        "media_type": "image",
                        "format": img.format,
                        "width": img.width,
                        "height": img.height,
                        "mode": img.mode,
                    })
                return base
            if shutil.which("ffprobe"):
                proc = subprocess.run(
                    [
                        "ffprobe",
                        "-v",
                        "quiet",
                        "-print_format",
                        "json",
                        "-show_format",
                        "-show_streams",
                        str(target),
                    ],
                    capture_output=True,
                    text=True,
                    timeout=15,
                )
                if proc.returncode == 0:
                    parsed = json.loads(proc.stdout)
                    base["media_type"] = "av"
                    base["ffprobe"] = parsed.get("format", {})
                    return base
            base["media_type"] = "binary"
            return base

        return await asyncio.to_thread(_probe)


class AudioTranscribeArgs(BaseModel):
    path: str = Field(..., min_length=1, description="Path to audio file (.wav, .mp3, .m4a, etc.)")
    model_size: str = Field(default="base", description="Local Whisper model size (tiny, base, small)")


class AudioTranscribeTool(WorkspaceTool):
    name = "audio_transcribe"
    description = "Transcribe a local audio file offline using faster-whisper or openai-whisper."
    risk_level = RiskLevel.SAFE
    category = "11 Audio & Video"
    args_schema = AudioTranscribeArgs

    async def execute(self, path: str, model_size: str = "base", **kwargs: Any) -> dict[str, Any]:
        target = self.resolve_path(path)
        if not target.is_file():
            raise FileNotFoundError(f"Audio file not found: {target}")

        if importlib.util.find_spec("faster_whisper") is not None:
            def _run_fw() -> dict[str, Any]:
                from faster_whisper import WhisperModel

                model = WhisperModel(model_size, device="cpu", compute_type="int8")
                segments, info = model.transcribe(str(target))
                text_parts = [seg.text.strip() for seg in segments if seg.text.strip()]
                return {
                    "path": str(target),
                    "engine": "faster_whisper",
                    "language": getattr(info, "language", "unknown"),
                    "text": " ".join(text_parts),
                }

            return await asyncio.to_thread(_run_fw)

        raise RuntimeError(
            "Local speech-to-text backend unavailable: install 'faster-whisper' or connect a speech MCP server."
        )


class VideoExtractFramesArgs(BaseModel):
    path: str = Field(..., min_length=1, description="Path to local video file")
    output_dir: str = Field(..., min_length=1, description="Directory to write extracted PNG frames")
    max_frames: int = Field(default=6, ge=1, le=30)


class VideoExtractFramesTool(WorkspaceTool):
    name = "video_extract_frames"
    description = "Extract sample PNG frames from a video using ffmpeg for visual inspection."
    risk_level = RiskLevel.CONTROLLED
    category = "11 Audio & Video"
    args_schema = VideoExtractFramesArgs

    async def execute(
        self,
        path: str,
        output_dir: str,
        max_frames: int = 6,
        **kwargs: Any,
    ) -> dict[str, Any]:
        src = self.resolve_path(path)
        dst = self.resolve_path(output_dir)
        if not src.is_file():
            raise FileNotFoundError(f"Video file not found: {src}")
        if not shutil.which("ffmpeg"):
            raise RuntimeError("Frame extraction requires 'ffmpeg' on PATH.")

        dst.mkdir(parents=True, exist_ok=True)
        pattern = str(dst / "frame_%03d.png")

        def _extract() -> dict[str, Any]:
            proc = subprocess.run(
                ["ffmpeg", "-y", "-i", str(src), "-vf", "fps=1", "-vframes", str(max_frames), pattern],
                capture_output=True,
                text=True,
                timeout=60,
            )
            if proc.returncode != 0:
                raise RuntimeError(f"ffmpeg frame extraction failed: {proc.stderr.strip()}")
            files = sorted(str(p) for p in dst.glob("frame_*.png"))
            return {"source": str(src), "output_dir": str(dst), "frame_count": len(files), "frames": files}

        return await asyncio.to_thread(_extract)
