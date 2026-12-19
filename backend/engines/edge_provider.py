"""Edge-TTS online neural speech provider with resilient retries."""

from __future__ import annotations

import asyncio
import time
from typing import Any

from backend.engines.base import SynthesisRequest, SynthesisResult, TTSEngineProvider


EDGE_VOICES = [
    {"value": "zh-CN-XiaoxiaoNeural", "label": "晓晓（通用自然女声）"},
    {"value": "zh-CN-YunxiNeural", "label": "云希（阳光年轻男声）"},
    {"value": "zh-CN-YunjianNeural", "label": "云健（沉稳叙事男声）"},
    {"value": "zh-CN-XiaoyiNeural", "label": "晓伊（轻快活泼女声）"},
    {"value": "zh-CN-YunyangNeural", "label": "云扬（专业播音男声）"},
    {"value": "zh-CN-liaoning-XiaobeiNeural", "label": "晓北（东北方言女声）"},
]

RETRY_DELAYS = (0.8, 1.8, 3.5)


def speed_to_edge_rate(speed: float) -> str:
    delta = round((float(speed) - 1.0) * 100)
    delta = max(-50, min(100, delta))
    return f"{delta:+d}%"


class EdgeTTSProvider(TTSEngineProvider):
    engine_id = "edge-tts"
    label = "Edge-TTS（在线神经语音）"
    description = "无需本地显卡与模型，联网即可极速生成高质量中文配音。"

    def descriptor(self) -> dict[str, Any]:
        return {
            "engine_id": self.engine_id,
            "label": self.label,
            "description": self.description,
            "capabilities": {
                "supports_quick": True,
                "supports_immersive_clone": False,
                "requires_gpu_sidecar": False,
                "requires_network": True,
            },
            "parameter_schema": [
                {
                    "key": "voice",
                    "label": "预设音色",
                    "type": "select",
                    "default": "zh-CN-XiaoxiaoNeural",
                    "options": EDGE_VOICES,
                },
                {
                    "key": "speed",
                    "label": "合成语速",
                    "type": "slider",
                    "min": 0.5,
                    "max": 2.0,
                    "step": 0.1,
                    "default": 1.0,
                },
            ],
        }

    def synthesize(self, request: SynthesisRequest) -> SynthesisResult:
        import edge_tts

        voice = str(request.voice or request.engine_options.get("voice") or "zh-CN-XiaoxiaoNeural")
        speed = float(request.engine_options.get("speed", request.speed or 1.0))
        rate = speed_to_edge_rate(speed)

        async def _run_once() -> bytes:
            comm = edge_tts.Communicate(request.text, voice=voice, rate=rate)
            chunks: list[bytes] = []
            async for chunk in comm.stream():
                if chunk.get("type") == "audio":
                    data = chunk.get("data")
                    if data:
                        chunks.append(data)
            return b"".join(chunks)

        last_err: Exception | None = None
        for attempt in range(len(RETRY_DELAYS) + 1):
            try:
                audio = asyncio.run(asyncio.wait_for(_run_once(), timeout=20.0))
                if audio:
                    return SynthesisResult(audio_bytes=audio, ext=".mp3")
                last_err = RuntimeError("Edge-TTS 返回空音频流")
            except Exception as exc:
                last_err = exc
                err_str = str(exc)
                # Do not waste 15+ seconds retrying deterministic 403 auth/clock errors
                if "403" in err_str or "Invalid response status" in err_str:
                    raise RuntimeError(
                        "Edge-TTS 在线接口返回 403（可能为微软风控限流、网络代理或系统时间偏差；建议改用本地 Qwen3-TTS 或 Windows 系统语音）"
                    ) from exc
            if attempt < len(RETRY_DELAYS):
                time.sleep(RETRY_DELAYS[attempt])
        raise RuntimeError(f"Edge-TTS 合成失败：{last_err}")
