# src/motor/gpu.py
from __future__ import annotations

from typing import Any


def info_gpu() -> dict[str, Any] | None:
    """VRAM livre/total da GPU 0 via NVML. None se não houver GPU NVIDIA visível."""
    try:
        import pynvml
    except ImportError:
        return None
    try:
        pynvml.nvmlInit()
    except Exception:  # noqa: BLE001 - sem driver/GPU
        return None
    try:
        memoria = pynvml.nvmlDeviceGetMemoryInfo(pynvml.nvmlDeviceGetHandleByIndex(0))
        return {"vram_livre_mb": memoria.free // 2**20, "vram_total_mb": memoria.total // 2**20}
    except Exception:  # noqa: BLE001
        return None
    finally:
        pynvml.nvmlShutdown()
