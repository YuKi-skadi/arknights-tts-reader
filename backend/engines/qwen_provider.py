"""Qwen3-TTS 0.6B / 1.7B Base voice-cloning engine providers."""

from __future__ import annotations

from typing import Any

from backend.engines.base import SynthesisRequest, SynthesisResult, TTSEngineProvider
from backend.services.compute_manager import ComputeManager


class Qwen3BaseProvider(TTSEngineProvider):
    def __init__(self, model_size: str, compute: ComputeManager) -> None:
        self.model_size = model_size
        self.compute = compute
        if model_size == "0.6B":
            self.engine_id = "qwen3-tts-0.6b"
            self.label = "Qwen3-TTS 0.6B（本地声音克隆 · 省显存）"
            self.description = "适合 6GB 显存显卡，快速进行单角色或多角色声音克隆。"
        else:
            self.engine_id = "qwen3-tts-1.7b"
            self.label = "Qwen3-TTS 1.7B（本地声音克隆 · 高表现力）"
            self.description = "更细腻的音色还原与语气情感，推荐 8GB+ 显存显卡。"

    def descriptor(self) -> dict[str, Any]:
        return {
            "engine_id": self.engine_id,
            "label": self.label,
            "description": self.description,
            "capabilities": {
                "supports_quick": True,
                "supports_immersive_clone": True,
                "requires_gpu_sidecar": True,
                "requires_network": False,
            },
            "parameter_schema": [
                {
                    "key": "gpu_backend",
                    "label": "推理后端",
                    "type": "select",
                    "default": "auto",
                    "options": [
                        {"value": "auto", "label": "跟随系统设置 / 自动检测"},
                        {"value": "cuda", "label": "NVIDIA CUDA"},
                        {"value": "rocm", "label": "AMD ROCm"},
                        {"value": "mps", "label": "Apple MPS (M 系列芯片)"},
                        {"value": "cpu", "label": "仅 CPU（不使用 GPU 加速）"},
                    ],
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
        backend = str(request.engine_options.get("gpu_backend") or "auto")
        speed = float(request.engine_options.get("speed", request.speed or 1.0))
        audio = self.compute.synthesize_qwen(
            model_size=self.model_size,
            backend=backend,
            text=request.text,
            speed=speed,
            clone_method=request.clone_method or "audio_only",
            reference_audio_path=request.reference_audio_path,
            reference_text=request.reference_text,
        )
        return SynthesisResult(audio_bytes=audio, ext=".wav")
