"""Windows SAPI local offline TTS provider."""

from __future__ import annotations

import os
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from backend.engines.base import SynthesisRequest, SynthesisResult, TTSEngineProvider


def _list_sapi_voices() -> list[dict[str, str]]:
    if os.name != "nt":
        return []
    script = (
        "Add-Type -AssemblyName System.Speech; "
        "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
        "$s.GetInstalledVoices() | ForEach-Object { $_.VoiceInfo.Name }"
    )
    try:
        out = subprocess.check_output(
            ["powershell.exe", "-NoProfile", "-Command", script],
            text=True,
            timeout=6,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        names = [line.strip() for line in out.splitlines() if line.strip()]
        return [{"value": n, "label": n} for n in names]
    except Exception:
        return [{"value": "Microsoft Huihui Desktop", "label": "Microsoft Huihui Desktop (默认)"}]


class WindowsSAPIProvider(TTSEngineProvider):
    engine_id = "windows-sapi"
    label = "Windows 系统语音（离线本地）"
    description = "使用 Windows 内置语音包离线合成，零显存占用且无需联网。"

    def __init__(self) -> None:
        self._voices_cache: list[dict[str, str]] | None = None

    def _voices(self) -> list[dict[str, str]]:
        if self._voices_cache is None:
            self._voices_cache = _list_sapi_voices()
        return self._voices_cache

    def descriptor(self) -> dict[str, Any]:
        voices = self._voices()
        default_voice = voices[0]["value"] if voices else ""
        return {
            "engine_id": self.engine_id,
            "label": self.label,
            "description": self.description,
            "capabilities": {
                "supports_quick": True,
                "supports_immersive_clone": False,
                "requires_gpu_sidecar": False,
                "requires_network": False,
            },
            "parameter_schema": [
                {
                    "key": "voice",
                    "label": "系统音色",
                    "type": "select",
                    "default": default_voice,
                    "options": voices,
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
        if os.name != "nt":
            raise RuntimeError("Windows SAPI 仅支持 Windows 系统")
        voice = str(request.voice or request.engine_options.get("voice") or "")
        speed = float(request.engine_options.get("speed", request.speed or 1.0))
        rate = max(-10, min(10, round((speed - 1.0) * 6)))

        with tempfile.TemporaryDirectory(prefix="ark_sapi_") as tmp:
            txt_path = Path(tmp) / "input.txt"
            wav_path = Path(tmp) / "out.wav"
            txt_path.write_text(request.text, encoding="utf-8")
            ps = (
                "Add-Type -AssemblyName System.Speech; "
                "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
                f"if ('{voice.replace(chr(39), chr(39)*2)}') {{ try {{ $s.SelectVoice('{voice.replace(chr(39), chr(39)*2)}') }} catch {{}} }}; "
                f"$s.Rate = {rate}; "
                f"$s.SetOutputToWaveFile('{str(wav_path).replace(chr(39), chr(39)*2)}'); "
                f"$t = Get-Content -Raw -Encoding UTF8 '{str(txt_path).replace(chr(39), chr(39)*2)}'; "
                "$s.Speak($t); "
                "$s.Dispose();"
            )
            proc = subprocess.run(
                ["powershell.exe", "-NoProfile", "-Command", ps],
                capture_output=True,
                text=True,
                timeout=60,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if proc.returncode != 0 or not wav_path.is_file():
                raise RuntimeError(f"Windows SAPI 合成失败：{proc.stderr.strip() or proc.stdout.strip()}")
            return SynthesisResult(audio_bytes=wav_path.read_bytes(), ext=".wav")
