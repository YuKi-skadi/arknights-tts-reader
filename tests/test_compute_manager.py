"""Unit tests for GPU hardware detection and manual acceleration backend switching."""

from __future__ import annotations

import unittest
from unittest.mock import patch

from backend.db.connection import Database
from backend.services.compute_manager import (
    ComputeManager,
    _is_discrete_gpu,
    build_sidecar_env,
    classify_gpu_backend,
    normalize_gpu_backend_setting,
)
from backend.ws_hub import EventHub


class TestGpuDetectionAndSwitching(unittest.TestCase):
    def test_classify_nvidia_discrete_returns_cuda(self) -> None:
        gpus = [
            {"name": "Intel(R) UHD Graphics 770", "vendor": "intel", "vram_mb": 128, "is_discrete": False},
            {"name": "NVIDIA GeForce RTX 4070", "vendor": "nvidia", "vram_mb": 12288, "is_discrete": True},
        ]
        self.assertEqual(classify_gpu_backend(gpus), "cuda")

    def test_classify_amd_discrete_with_igpu_returns_rocm(self) -> None:
        gpus = [
            {"name": "AMD Radeon RX 9070 XT", "vendor": "amd", "vram_mb": 16191, "is_discrete": True},
            {"name": "AMD Radeon(TM) Graphics", "vendor": "amd", "vram_mb": 512, "is_discrete": False},
        ]
        self.assertEqual(classify_gpu_backend(gpus), "rocm")

    def test_classify_apple_silicon_returns_mps(self) -> None:
        gpus = [
            {"name": "Apple M3 Pro (Apple MPS)", "vendor": "apple", "vram_mb": 18432, "is_discrete": True},
        ]
        self.assertEqual(classify_gpu_backend(gpus), "mps")

    def test_classify_integrated_only_returns_cpu(self) -> None:
        self.assertFalse(_is_discrete_gpu("amd", "AMD Radeon(TM) Graphics", 512))
        self.assertFalse(_is_discrete_gpu("amd", "AMD Radeon(TM) 780M", 4096))
        self.assertFalse(_is_discrete_gpu("intel", "Intel(R) Iris(R) Xe Graphics", 128))
        gpus = [
            {"name": "AMD Radeon(TM) Graphics", "vendor": "amd", "vram_mb": 512, "is_discrete": False},
            {"name": "Intel(R) UHD Graphics", "vendor": "intel", "vram_mb": 128, "is_discrete": False},
        ]
        self.assertEqual(classify_gpu_backend(gpus), "cpu")
        self.assertEqual(classify_gpu_backend([]), "cpu")

    def test_is_discrete_gpu_classification(self) -> None:
        self.assertTrue(_is_discrete_gpu("amd", "AMD Radeon RX 9070 XT", 16191))
        self.assertTrue(_is_discrete_gpu("amd", "AMD Radeon RX 6600", 8192))
        self.assertTrue(_is_discrete_gpu("nvidia", "NVIDIA GeForce RTX 3060", 12288))
        self.assertFalse(_is_discrete_gpu("other", "Microsoft Basic Render Driver", 0))

    def test_normalize_gpu_backend_setting(self) -> None:
        self.assertEqual(normalize_gpu_backend_setting("ROCm"), "rocm")
        self.assertEqual(normalize_gpu_backend_setting("CUDA"), "cuda")
        self.assertEqual(normalize_gpu_backend_setting("MPS"), "mps")
        self.assertEqual(normalize_gpu_backend_setting("cpu"), "cpu")
        self.assertEqual(normalize_gpu_backend_setting("invalid"), "auto")
        self.assertEqual(normalize_gpu_backend_setting(None), "auto")

    def test_manual_setting_override_in_compute_manager(self) -> None:
        db = Database(":memory:")
        events = EventHub()
        compute = ComputeManager(db, events)
        try:
            with patch(
                "backend.services.compute_manager.detect_preferred_gpu_backend",
                return_value="rocm",
            ), patch(
                "backend.services.compute_manager.detect_hardware_gpus",
                return_value=[
                    {"name": "AMD Radeon RX 9070 XT", "vendor": "amd", "vram_mb": 16191, "is_discrete": True}
                ],
            ):
                self.assertEqual(compute.resolve_effective_backend("auto"), "rocm")
                self.assertEqual(compute.status()["backend"], "rocm")

                db.set_settings({"default_gpu_backend": "cpu"})
                self.assertEqual(compute.resolve_effective_backend("auto"), "cpu")
                self.assertEqual(compute.status()["backend"], "cpu")
                self.assertEqual(compute.diagnostics()["detected_backend"], "rocm")
                self.assertEqual(compute.diagnostics()["effective_backend"], "cpu")

                db.set_settings({"default_gpu_backend": "mps"})
                self.assertEqual(compute.resolve_effective_backend("auto"), "mps")
                self.assertEqual(compute.status()["backend"], "mps")

                db.set_settings({"default_gpu_backend": "cuda"})
                self.assertEqual(compute.resolve_effective_backend(""), "cuda")
                self.assertEqual(compute.resolve_effective_backend("rocm"), "rocm")
        finally:
            compute.shutdown()
            db.close()

    def test_build_sidecar_env_by_backend(self) -> None:
        env_cuda = build_sidecar_env("cuda")
        self.assertEqual(env_cuda.get("CUDA_MODULE_LOADING"), "LAZY")
        self.assertNotIn("MIOPEN_USER_DB_PATH", env_cuda)

        env_rocm = build_sidecar_env("rocm")
        self.assertIn("MIOPEN_USER_DB_PATH", env_rocm)
        self.assertIn("MIOPEN_CUSTOM_CACHE_DIR", env_rocm)

        env_mps = build_sidecar_env("mps")
        self.assertEqual(env_mps.get("PYTORCH_ENABLE_MPS_FALLBACK"), "1")
        self.assertNotIn("CUDA_MODULE_LOADING", env_mps)
        self.assertNotIn("MIOPEN_USER_DB_PATH", env_mps)

        env_cpu = build_sidecar_env("cpu")
        self.assertEqual(env_cpu.get("CUDA_VISIBLE_DEVICES"), "")
        self.assertEqual(env_cpu.get("HIP_VISIBLE_DEVICES"), "")
        self.assertNotIn("MIOPEN_USER_DB_PATH", env_cpu)


if __name__ == "__main__":
    unittest.main()
