"""Wave 2 Multimodal Vision & Audio/Video Tools (local Pillow, Windows OCR / Tesseract, Media)."""

from __future__ import annotations

import asyncio
import importlib.util
from pathlib import Path
import shutil
import subprocess
from typing import Any, Optional
import wave
from PIL import Image, ImageStat
from pydantic import BaseModel, Field

from backend.app.models.agent import RiskLevel
from backend.app.tools.base import BaseTool
from backend.app.tools.registry import ToolRegistry


def _resolve_media(raw_path: str, workspace_root: Path, unrestricted: bool) -> Path:
    p = Path(raw_path)
    resolved = p.resolve() if p.is_absolute() else (workspace_root / p).resolve()
    if not unrestricted:
        ws = workspace_root.resolve()
        if resolved != ws and ws not in resolved.parents:
            raise ValueError(f"Media path '{resolved}' is outside workspace '{ws}'.")
    return resolved


class VisionImageArgs(BaseModel):
    path: str = Field(..., min_length=1, description="Path to image file (.png, .jpg, .bmp, .webp)")


class VisionAnalyzeImageTool(BaseTool):
    name = "vision_analyze_image"
    description = "Analyze image dimensions, format, color statistics, dominant palette, and EXIF."
    risk_level = RiskLevel.SAFE
    category = "10 Vision & Image"
    args_schema = VisionImageArgs

    def __init__(self, workspace_root: Path, allow_unrestricted: bool = True):
        self.workspace_root = workspace_root
        self.allow_unrestricted = allow_unrestricted

    async def execute(self, path: str, **kwargs: Any) -> dict[str, Any]:
        target = _resolve_media(path, self.workspace_root, self.allow_unrestricted)
        if not target.is_file():
            raise FileNotFoundError(f"Image file not found: {target}")

        def _analyze() -> dict[str, Any]:
            with Image.open(target) as img:
                width, height = img.size
                fmt = img.format or target.suffix.lstrip(".").upper()
                mode = img.mode
                rgb = img.convert("RGB")
                stat = ImageStat.Stat(rgb)
                mean_rgb = [round(v, 1) for v in stat.mean[:3]]
                # Quantize a small thumbnail for top dominant colors
                thumb = rgb.resize((64, 64))
                quant = thumb.quantize(colors=5)
                palette_raw = quant.getpalette() or []
                counts = sorted(quant.getcolors() or [], reverse=True)
                dominant: list[str] = []
                for _, idx in counts[:5]:
                    base = idx * 3
                    if base + 2 < len(palette_raw):
                        r, g, b = palette_raw[base : base + 3]
                        dominant.append(f"#{r:02x}{g:02x}{b:02x}")
                exif_info: dict[str, str] = {}
                try:
                    raw_exif = img.getexif()
                    for tag_id, val in list(raw_exif.items())[:12]:
                        exif_info[str(tag_id)] = str(val)[:120]
                except Exception:
                    pass
                return {
                    "path": str(target),
                    "format": fmt,
                    "mode": mode,
                    "width": width,
                    "height": height,
                    "aspect_ratio": round(width / height, 3) if height else 0.0,
                    "mean_rgb": mean_rgb,
                    "dominant_hex": dominant,
                    "exif": exif_info,
                }

        return await asyncio.to_thread(_analyze)


class VisionOcrArgs(BaseModel):
    path: str = Field(..., min_length=1, description="Path to image file for OCR text extraction")
    language: str = Field(default="en-US", description="BCP-47 OCR language tag (e.g. 'en-US')")


class VisionOcrTool(BaseTool):
    name = "vision_ocr"
    description = "Extract printed text from a local image via Tesseract or Windows WinRT OCR."
    risk_level = RiskLevel.SAFE
    category = "10 Vision & Image"
    args_schema = VisionOcrArgs

    def __init__(self, workspace_root: Path, allow_unrestricted: bool = True):
        self.workspace_root = workspace_root
        self.allow_unrestricted = allow_unrestricted

    async def execute(self, path: str, language: str = "en-US", **kwargs: Any) -> dict[str, Any]:
        target = _resolve_media(path, self.workspace_root, self.allow_unrestricted)
        if not target.is_file():
            raise FileNotFoundError(f"Image file not found: {target}")

        def _ocr() -> dict[str, Any]:
            if shutil.which("tesseract"):
                proc = subprocess.run(
                    ["tesseract", str(target), "stdout", "--quiet"],
                    capture_output=True,
                    text=True,
                    timeout=30,
                )
                if proc.returncode == 0:
                    return {"path": str(target), "engine": "tesseract", "text": proc.stdout.strip()}

            # Fallback to built-in Windows.Media.Ocr WinRT API via PowerShell on Windows
            escaped = str(target).replace("'", "''")
            ps_script = f"""
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Storage.StorageFile, Windows.Storage, ContentType=WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType=WindowsRuntime]
$null = [Windows.Media.Ocr.OcrEngine, Windows.Media.Ocr, ContentType=WindowsRuntime]
$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {{ $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' }})[0]
function Await($WinRtTask, $ResultType) {{
  $netTask = $asTaskGeneric.MakeGenericMethod($ResultType).Invoke($null, @($WinRtTask))
  $netTask.Wait() | Out-Null
  return $netTask.Result
}}
$file = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync('{escaped}')) ([Windows.Storage.StorageFile])
$stream = Await ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
$decoder = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
$bitmap = Await ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
if ($null -eq $engine) {{ throw 'Windows OCR language pack unavailable' }}
$result = Await ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
Write-Output $result.Text
"""
            proc = subprocess.run(
                ["powershell", "-NoProfile", "-Command", ps_script],
                capture_output=True,
                text=True,
                timeout=30,
            )
            if proc.returncode != 0:
                raise RuntimeError(f"Local OCR failed: {proc.stderr.strip() or proc.stdout.strip()}")
            return {"path": str(target), "engine": "windows_winrt_ocr", "text": proc.stdout.strip()}

        return await asyncio.to_thread(_ocr)


class MediaPathArgs(BaseModel):
    path: str = Field(..., min_length=1, description="Path to audio, video, or image file")


class MediaMetadataTool(BaseTool):
    name = "media_metadata"
    description = "Inspect audio/video/image technical metadata (duration, channels, dimensions, size)."
    risk_level = RiskLevel.SAFE
    category = "11 Audio & Video"
    args_schema = MediaPathArgs

    def __init__(self, workspace_root: Path, allow_unrestricted: bool = True):
        self.workspace_root = workspace_root
        self.allow_unrestricted = allow_unrestricted

    async def execute(self, path: str, **kwargs: Any) -> dict[str, Any]:
        target = _resolve_media(path, self.workspace_root, self.allow_unrestricted)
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
                    import json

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


class AudioTranscribeTool(BaseTool):
    name = "audio_transcribe"
    description = "Transcribe a local audio file offline using faster-whisper or openai-whisper."
    risk_level = RiskLevel.SAFE
    category = "11 Audio & Video"
    args_schema = AudioTranscribeArgs

    def __init__(self, workspace_root: Path, allow_unrestricted: bool = True):
        self.workspace_root = workspace_root
        self.allow_unrestricted = allow_unrestricted

    async def execute(self, path: str, model_size: str = "base", **kwargs: Any) -> dict[str, Any]:
        target = _resolve_media(path, self.workspace_root, self.allow_unrestricted)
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


class VideoExtractFramesTool(BaseTool):
    name = "video_extract_frames"
    description = "Extract sample PNG frames from a video using ffmpeg for visual inspection."
    risk_level = RiskLevel.CONTROLLED
    category = "11 Audio & Video"
    args_schema = VideoExtractFramesArgs

    def __init__(self, workspace_root: Path, allow_unrestricted: bool = True):
        self.workspace_root = workspace_root
        self.allow_unrestricted = allow_unrestricted

    async def execute(
        self,
        path: str,
        output_dir: str,
        max_frames: int = 6,
        **kwargs: Any,
    ) -> dict[str, Any]:
        src = _resolve_media(path, self.workspace_root, self.allow_unrestricted)
        dst = _resolve_media(output_dir, self.workspace_root, self.allow_unrestricted)
        if not src.is_file():
            raise FileNotFoundError(f"Video file not found: {src}")
        if not shutil.which("ffmpeg"):
            raise RuntimeError("Frame extraction requires 'ffmpeg' on PATH.")

        dst.mkdir(parents=True, exist_ok=True)
        pattern = str(dst / "frame_%03d.png")

        def _extract() -> dict[str, Any]:
            proc = subprocess.run(
                [
                    "ffmpeg",
                    "-y",
                    "-i",
                    str(src),
                    "-vf",
                    "fps=1",
                    "-vframes",
                    str(max_frames),
                    pattern,
                ],
                capture_output=True,
                text=True,
                timeout=60,
            )
            if proc.returncode != 0:
                raise RuntimeError(f"ffmpeg frame extraction failed: {proc.stderr.strip()}")
            files = sorted(str(p) for p in dst.glob("frame_*.png"))
            return {"source": str(src), "output_dir": str(dst), "frame_count": len(files), "frames": files}

        return await asyncio.to_thread(_extract)


def register_media_tools(
    registry: ToolRegistry,
    workspace_root: Path,
    allow_unrestricted: bool = True,
) -> list[str]:
    tools: list[BaseTool] = [
        VisionAnalyzeImageTool(workspace_root, allow_unrestricted),
        VisionOcrTool(workspace_root, allow_unrestricted),
        MediaMetadataTool(workspace_root, allow_unrestricted),
        AudioTranscribeTool(workspace_root, allow_unrestricted),
        VideoExtractFramesTool(workspace_root, allow_unrestricted),
    ]
    for tool in tools:
        registry.register(tool)
    return [t.name for t in tools]
