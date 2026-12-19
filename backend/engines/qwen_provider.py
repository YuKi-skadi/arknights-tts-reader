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
                    "key": "batch_size",
                    "label": "批量并行策略（按字数自动分批）",
                    "type": "select",
                    "default": "auto",
                    "options": [
                        {"value": "auto", "label": "跟随系统设置（推荐）"},
                        {"value": "1", "label": "1 句 · 逐句串行（最省显存）"},
                        {"value": "2", "label": "2 句并行（6GB 显存稳妥）"},
                        {"value": "4", "label": "4 句并行（8-12GB 显存推荐）"},
                        {"value": "6", "label": "6 句并行（12GB+ 显存）"},
                        {"value": "8", "label": "8 句并行（16GB+ 显存）"},
                        {"value": "12", "label": "12 句并行（24GB 大显存）"},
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

    def fingerprint_fields(self, request: SynthesisRequest) -> dict[str, Any]:
        """CAS deduplication key fields: strictly separates 0.6B vs 1.7B while remaining portable
        across machines/drives and independent of execution-only options (gpu_backend, batch_size)."""
        speed = round(float(request.engine_options.get("speed", request.speed or 1.0)), 2)
        clone_method = str(request.clone_method or "audio_only")
        return {
            "engine_id": self.engine_id,
            "model_size": self.model_size,
            "speed": speed,
            "clone_method": clone_method,
            "ref_text": str(request.reference_text or "").strip() if clone_method == "audio_text" else "",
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

    def synthesize_batch(self, requests: list[SynthesisRequest]) -> list[SynthesisResult]:
        if not requests:
            return []
        if len(requests) == 1:
            return [self.synthesize(requests[0])]
        first = requests[0]
        backend = str(first.engine_options.get("gpu_backend") or "auto")
        items = [
            {
                "text": req.text,
                "speed": round(float(req.engine_options.get("speed", req.speed or 1.0)), 2),
                "clone_method": req.clone_method or "audio_only",
                "reference_audio_path": req.reference_audio_path,
                "reference_text": req.reference_text,
            }
            for req in requests
        ]
        audios = self.compute.synthesize_qwen_batch(
            model_size=self.model_size,
            backend=backend,
            items=items,
        )
        return [SynthesisResult(audio_bytes=a, ext=".wav") for a in audios]
