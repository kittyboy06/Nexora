"""Local Image Analysis & OCR Vision Tools (Pillow + Tesseract / Windows WinRT OCR)."""

from __future__ import annotations

import asyncio
import shutil
import subprocess
from typing import Any

from PIL import Image, ImageStat
from pydantic import BaseModel, Field

from backend.app.models.agent import RiskLevel
from backend.app.tools.base import WorkspaceTool


class VisionImageArgs(BaseModel):
    path: str = Field(..., min_length=1, description="Path to image file (.png, .jpg, .bmp, .webp)")


class VisionAnalyzeImageTool(WorkspaceTool):
    name = "vision_analyze_image"
    description = "Analyze image dimensions, format, color statistics, dominant palette, and EXIF."
    risk_level = RiskLevel.SAFE
    category = "10 Vision & Image"
    args_schema = VisionImageArgs

    async def execute(self, path: str, **kwargs: Any) -> dict[str, Any]:
        target = self.resolve_path(path)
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
                quant = rgb.resize((64, 64)).quantize(colors=5)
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
                    for tag_id, val in list(img.getexif().items())[:12]:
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


class VisionOcrTool(WorkspaceTool):
    name = "vision_ocr"
    description = "Extract printed text from a local image via Tesseract or Windows WinRT OCR."
    risk_level = RiskLevel.SAFE
    category = "10 Vision & Image"
    args_schema = VisionOcrArgs

    async def execute(self, path: str, language: str = "en-US", **kwargs: Any) -> dict[str, Any]:
        target = self.resolve_path(path)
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
