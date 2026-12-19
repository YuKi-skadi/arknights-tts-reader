"""Abstract TTS engine interface and declarative parameter schema."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class SynthesisRequest:
    text: str
    engine_options: dict[str, Any] = field(default_factory=dict)
    voice: str = ""
    speed: float = 1.0
    reference_audio_path: str = ""
    reference_text: str = ""
    clone_method: str = "audio_only"


@dataclass(frozen=True)
class SynthesisResult:
    audio_bytes: bytes
    ext: str  # '.wav' | '.mp3'


class TTSEngineProvider(ABC):
    engine_id: str
    label: str
    description: str

    @abstractmethod
    def descriptor(self) -> dict[str, Any]:
        """Return declarative capabilities & parameter_schema for dynamic UI rendering."""

    @abstractmethod
    def synthesize(self, request: SynthesisRequest) -> SynthesisResult:
        """Synthesize a single dialogue line into raw audio bytes."""

    def synthesize_batch(self, requests: list[SynthesisRequest]) -> list[SynthesisResult]:
        """Synthesize a batch of lines; subclasses may override for parallel GPU batching."""
        return [self.synthesize(req) for req in requests]

    def fingerprint_fields(self, request: SynthesisRequest) -> dict[str, Any]:
        """Fields participating in the CAS deduplication synthesis key."""
        return {
            "engine_id": self.engine_id,
            "voice": request.voice,
            "speed": round(float(request.speed), 2),
            "options": request.engine_options,
            "ref_audio": request.reference_audio_path,
            "ref_text": request.reference_text if request.clone_method == "audio_text" else "",
            "clone_method": request.clone_method,
        }
