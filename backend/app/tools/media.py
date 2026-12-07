"""Wave 2 Multimodal Vision & Audio/Video Tools facade and registration."""

from __future__ import annotations

from pathlib import Path

from backend.app.tools.av_tools import (
    AudioTranscribeArgs,
    AudioTranscribeTool,
    MediaMetadataTool,
    MediaPathArgs,
    VideoExtractFramesArgs,
    VideoExtractFramesTool,
)
from backend.app.tools.base import BaseTool
from backend.app.tools.registry import ToolRegistry
from backend.app.tools.vision_tools import (
    VisionAnalyzeImageTool,
    VisionImageArgs,
    VisionOcrArgs,
    VisionOcrTool,
)

__all__ = [
    "AudioTranscribeArgs",
    "AudioTranscribeTool",
    "MediaMetadataTool",
    "MediaPathArgs",
    "VideoExtractFramesArgs",
    "VideoExtractFramesTool",
    "VisionAnalyzeImageTool",
    "VisionImageArgs",
    "VisionOcrArgs",
    "VisionOcrTool",
    "register_media_tools",
]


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
