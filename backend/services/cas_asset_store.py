"""Content-addressed audio store (SHA-256 CAS) with leading silence trim and GC."""

from __future__ import annotations

import hashlib
import io
import mimetypes
import struct
import time
import wave
from pathlib import Path
from typing import Any

from backend.config import cas_dir
from backend.db.connection import Database


MIME_BY_EXT = {
    ".wav": "audio/wav",
    ".mp3": "audio/mpeg",
    ".ogg": "audio/ogg",
    ".flac": "audio/flac",
    ".m4a": "audio/mp4",
}


def trim_wav_leading_silence(
    wav_bytes: bytes,
    threshold_db: float = -45.0,
    keep_lead_ms: int = 15,
) -> tuple[bytes, int | None, int | None]:
    """Trim leading silence from 16-bit PCM WAV bytes to remove TTS cold-start lag.

    Returns (processed_bytes, duration_ms, sample_rate).
    If input is not standard 16-bit PCM WAV, returns original bytes untouched.
    """
    try:
        with wave.open(io.BytesIO(wav_bytes), "rb") as reader:
            channels = reader.getnchannels()
            sampwidth = reader.getsampwidth()
            sample_rate = reader.getframerate()
            n_frames = reader.getnframes()
            raw = reader.readframes(n_frames)
        if sampwidth != 2 or channels < 1 or sample_rate <= 0 or n_frames == 0:
            duration = int(round((n_frames / sample_rate) * 1000)) if sample_rate > 0 else None
            return wav_bytes, duration, sample_rate or None

        threshold_amp = int(32767.0 * (10.0 ** (threshold_db / 20.0)))
        frame_stride = channels * 2
        step_frames = max(1, int(sample_rate * 0.005))  # 5ms probe windows
        first_active_frame = 0
        found = False
        for frame_idx in range(0, n_frames, step_frames):
            byte_offset = frame_idx * frame_stride
            end_offset = min(len(raw), (frame_idx + step_frames) * frame_stride)
            chunk = raw[byte_offset:end_offset]
            sample_count = len(chunk) // 2
            if sample_count <= 0:
                break
            samples = struct.unpack(f"<{sample_count}h", chunk)
            if max(abs(s) for s in samples) >= threshold_amp:
                first_active_frame = frame_idx
                found = True
                break

        if not found:
            duration = int(round((n_frames / sample_rate) * 1000))
            return wav_bytes, duration, sample_rate

        lead_frames = int(sample_rate * (keep_lead_ms / 1000.0))
        start_frame = max(0, first_active_frame - lead_frames)
        if start_frame == 0:
            duration = int(round((n_frames / sample_rate) * 1000))
            return wav_bytes, duration, sample_rate

        trimmed_raw = raw[start_frame * frame_stride:]
        remaining_frames = len(trimmed_raw) // frame_stride
        buf = io.BytesIO()
        with wave.open(buf, "wb") as writer:
            writer.setnchannels(channels)
            writer.setsampwidth(sampwidth)
            writer.setframerate(sample_rate)
            writer.writeframes(trimmed_raw)
        duration = int(round((remaining_frames / sample_rate) * 1000))
        return buf.getvalue(), duration, sample_rate
    except Exception:
        return wav_bytes, None, None


def probe_wav_info(wav_bytes: bytes) -> tuple[int | None, int | None]:
    try:
        with wave.open(io.BytesIO(wav_bytes), "rb") as reader:
            sr = reader.getframerate()
            nf = reader.getnframes()
            if sr > 0:
                return int(round((nf / sr) * 1000)), sr
    except Exception:
        pass
    return None, None


class CasAssetStore:
    """SHA-256 content-addressed audio store backed by SQLite metadata."""

    def __init__(self, db: Database, root: Path | None = None) -> None:
        self.db = db
        self.root = (root or cas_dir()).resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def normalize_ext(ext: str) -> str:
        value = str(ext or ".wav").strip().lower()
        if not value.startswith("."):
            value = "." + value
        return value

    def asset_path(self, sha256: str, ext: str) -> Path:
        clean_ext = self.normalize_ext(ext)
        return self.root / sha256[:2] / f"{sha256}{clean_ext}"

    def resolve_path(self, sha256: str) -> tuple[Path, str] | None:
        row = self.db.query_one(
            "SELECT sha256, ext, mime_type FROM audio_assets WHERE sha256 = ?",
            (sha256,),
        )
        if row is None:
            return None
        path = self.asset_path(str(row["sha256"]), str(row["ext"]))
        if not path.is_file():
            return None
        return path, str(row["mime_type"])

    def find_by_synthesis_key(self, synthesis_key: str) -> dict[str, Any] | None:
        row = self.db.query_one(
            "SELECT * FROM audio_assets WHERE synthesis_key = ?",
            (synthesis_key,),
        )
        if row is None:
            return None
        path = self.asset_path(str(row["sha256"]), str(row["ext"]))
        if not path.is_file():
            return None
        return row

    def store_bytes(
        self,
        data: bytes,
        ext: str,
        source_kind: str,
        *,
        synthesis_key: str | None = None,
        trim_silence: bool = False,
    ) -> dict[str, Any]:
        clean_ext = self.normalize_ext(ext)
        duration_ms: int | None = None
        sample_rate: int | None = None
        payload = data
        if clean_ext == ".wav":
            if trim_silence:
                payload, duration_ms, sample_rate = trim_wav_leading_silence(data)
            else:
                duration_ms, sample_rate = probe_wav_info(data)

        sha256 = hashlib.sha256(payload).hexdigest()
        target = self.asset_path(sha256, clean_ext)
        if not target.is_file():
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp = target.with_suffix(target.suffix + ".tmp")
            tmp.write_bytes(payload)
            tmp.replace(target)

        mime_type = MIME_BY_EXT.get(clean_ext) or mimetypes.guess_type(f"a{clean_ext}")[0] or "application/octet-stream"
        now = int(time.time())
        with self.db.transaction() as conn:
            conn.execute(
                "INSERT INTO audio_assets(sha256, ext, mime_type, size_bytes, duration_ms, sample_rate, source_kind, synthesis_key, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(sha256) DO UPDATE SET synthesis_key = COALESCE(audio_assets.synthesis_key, excluded.synthesis_key)",
                (sha256, clean_ext, mime_type, len(payload), duration_ms, sample_rate, source_kind, synthesis_key, now),
            )
            row = conn.execute("SELECT * FROM audio_assets WHERE sha256 = ?", (sha256,)).fetchone()
        return dict(row) if row is not None else {
            "sha256": sha256,
            "ext": clean_ext,
            "mime_type": mime_type,
            "size_bytes": len(payload),
            "duration_ms": duration_ms,
            "sample_rate": sample_rate,
            "source_kind": source_kind,
            "synthesis_key": synthesis_key,
            "created_at": now,
        }

    def gc_unreferenced(self) -> dict[str, int]:
        """Delete CAS audio files with zero database references."""
        orphans = self.db.query_all(
            """
            SELECT a.sha256, a.ext, a.size_bytes
            FROM audio_assets a
            WHERE NOT EXISTS (SELECT 1 FROM operator_voice_records r WHERE r.audio_sha256 = a.sha256)
              AND NOT EXISTS (SELECT 1 FROM custom_voices c WHERE c.audio_sha256 = a.sha256)
              AND NOT EXISTS (SELECT 1 FROM cast_bindings b WHERE b.resolved_audio_sha256 = a.sha256)
              AND NOT EXISTS (SELECT 1 FROM voice_pack_lines l WHERE l.audio_sha256 = a.sha256)
            """
        )
        removed_files = 0
        freed_bytes = 0
        with self.db.transaction() as conn:
            for item in orphans:
                sha = str(item["sha256"])
                ext = str(item["ext"])
                path = self.asset_path(sha, ext)
                if path.is_file():
                    try:
                        path.unlink()
                        removed_files += 1
                        freed_bytes += int(item["size_bytes"] or 0)
                    except OSError:
                        continue
                conn.execute("DELETE FROM audio_assets WHERE sha256 = ?", (sha,))
        return {"removed_files": removed_files, "freed_bytes": freed_bytes}
