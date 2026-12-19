"""Dynamic TTS engine registry."""

from __future__ import annotations

from typing import Any

from backend.engines.base import TTSEngineProvider
from backend.engines.edge_provider import EdgeTTSProvider
from backend.engines.qwen_provider import Qwen3BaseProvider
from backend.engines.sapi_provider import WindowsSAPIProvider
from backend.services.compute_manager import ComputeManager


class EngineRegistry:
    def __init__(self, compute: ComputeManager) -> None:
        self._providers: dict[str, TTSEngineProvider] = {}
        self.register(EdgeTTSProvider())
        self.register(Qwen3BaseProvider("0.6B", compute))
        self.register(Qwen3BaseProvider("1.7B", compute))
        self.register(WindowsSAPIProvider())

    def register(self, provider: TTSEngineProvider) -> None:
        self._providers[provider.engine_id] = provider

    def get(self, engine_id: str) -> TTSEngineProvider:
        if engine_id not in self._providers:
            raise KeyError(f"未注册的语音引擎：{engine_id}")
        return self._providers[engine_id]

    def list_descriptors(self) -> list[dict[str, Any]]:
        return [p.descriptor() for p in self._providers.values()]
