"""Configuration loader, Pydantic schemas, and Windows-safe utilities."""

from __future__ import annotations

import ctypes
import math
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv
from pydantic import BaseModel, Field


PROJECT_ROOT = Path(__file__).resolve().parent.parent


class ProjectConfig(BaseModel):
    workspace_dir: Path = Field(default=Path("workspace"))
    prompts_dir: Path = Field(default=Path("prompts"))
    default_video: Path = Field(
        default=Path("video_demo/The Home Repo The effortless multi-repo agent setup.mp4")
    )


class HardwareConfig(BaseModel):
    device: str = "auto"
    cuda_compute_type: str = "int8"
    cpu_compute_type: str = "int8"
    max_cpu_percent: int = Field(default=80, ge=10, le=100)
    low_priority: bool = True


class Stage1Config(BaseModel):
    engine: str = "demucs_py"  # demucs_py (mặc định CUDA) | demucs_rs (Vulkan GPU) | auto
    demucs_rs_bin: Path = Field(default=Path("vendor/demucs_rs/demucs.exe"))
    demucs_rs_release_tag: str = "v0.3.4"
    demucs_rs_daemon: bool = True
    demucs_rs_keep_alive: bool = True
    model: str = "htdemucs"
    sample_rate: int = 44100
    channels: int = 2
    gpu_segment_sec: int = 5
    gpu_fallback_segments: list[int] = Field(default_factory=lambda: [5, 4, 3])
    shifts: int = 0
    overlap: float = 0.15
    chunk_sec: int = Field(default=600, ge=60, le=1800)
    chunk_overlap_sec: float = Field(default=2.0, ge=0.0, le=10.0)
    skip_separate_bg_db: float = -18.0


class Stage2Config(BaseModel):
    asr_engine: str = "tinyasr"  # tinyasr | whisperx
    tinyasr_beam: int = Field(default=4, ge=0, le=8)
    tinyasr_models_dir: Path = Field(default=Path("vendor/tinyasr_models"))
    model_size: str = "medium"
    language: str = "en"
    batch_size: int = 8
    vad_onset: float = 0.5
    vad_offset: float = 0.363
    min_segment_sec: float = 1.5
    max_segment_sec: float = 7.0
    pause_split_sec: float = 0.4


class TranslationContext(BaseModel):
    domain: str = "General / Tech Tutorial"
    tone: str = "Tự nhiên, gần gũi (xưng 'mình - các bạn')"
    glossary: dict[str, str] = Field(default_factory=dict)


class Stage3Config(BaseModel):
    syllables_per_sec: float = 4.8
    min_syllables: int = 3
    min_fill_ratio: float = Field(default=0.80, ge=0.5, le=0.95)
    batch_size: int = 25
    prev_context_size: int = 2
    next_context_size: int = 2
    max_retries: int = 2
    forbidden_tts_chars: str = "[]()*_/#&"
    agy_bin: str = "agy.EXE"
    agy_effort: str = "low"
    agy_model: str = ""
    agy_concurrency: int = 3
    agy_timeout_sec: int = 180
    agy_max_retries: int = 2
    default_context: TranslationContext = Field(default_factory=TranslationContext)


class Stage4Config(BaseModel):
    model_id: str = "zeroweight-ai/ZeroTTS"
    device: str = "auto"  # auto | cuda | cpu
    batch_size: int = Field(default=8, ge=1, le=64)
    gpu_fallback_batches: list[int] = Field(default_factory=lambda: [8, 4, 2, 1])
    voice: str = "quangminh"
    cfg_scale: float = 1.0
    audio_temperature: float = 0.8
    silence_thresh_db: float = -42.0
    min_silence_ms: int = 80
    keep_silence_ms: int = 40


class Stage5Config(BaseModel):
    safety_gap_sec: float = 0.15
    max_borrow_sec: float = 0.80
    min_normal_speed: float = Field(default=0.85, ge=0.75, le=1.0)
    slowdown_trigger_ratio: float = Field(default=0.90, ge=0.70, le=0.98)
    max_center_shift_sec: float = Field(default=0.25, ge=0.0, le=0.5)
    max_normal_speed: float = 1.25
    max_forced_speed: float = 1.35
    prefer_rubberband: bool = True
    sync_vi_srt: bool = True


class Stage6Config(BaseModel):
    target_lufs: float = -14.0
    true_peak_db: float = -1.5
    lra: float = 11.0
    ducking_threshold: float = 0.03
    ducking_ratio: float = 6.0
    ducking_attack_ms: int = 20
    ducking_release_ms: int = 250
    embed_soft_sub: bool = True


class WebConfig(BaseModel):
    host: str = "127.0.0.1"
    port: int = 8000


class AppConfig(BaseModel):
    project: ProjectConfig = Field(default_factory=ProjectConfig)
    hardware: HardwareConfig = Field(default_factory=HardwareConfig)
    stage1_separate: Stage1Config = Field(default_factory=Stage1Config)
    stage2_transcribe: Stage2Config = Field(default_factory=Stage2Config)
    stage3_translate: Stage3Config = Field(default_factory=Stage3Config)
    stage4_tts: Stage4Config = Field(default_factory=Stage4Config)
    stage5_sync: Stage5Config = Field(default_factory=Stage5Config)
    stage6_mux: Stage6Config = Field(default_factory=Stage6Config)
    web: WebConfig = Field(default_factory=WebConfig)


def load_config(config_path: Path | None = None) -> AppConfig:
    """Load `.env` and `config.yaml`, applying environment overrides."""
    load_dotenv(PROJECT_ROOT / ".env", encoding="utf-8")

    env_cfg = os.getenv("CONFIG_PATH")
    resolved_path = config_path or (PROJECT_ROOT / (env_cfg or "config.yaml"))
    raw: dict[str, Any] = {}
    if resolved_path.exists():
        with resolved_path.open("r", encoding="utf-8") as f:
            raw = yaml.safe_load(f) or {}

    cfg = AppConfig.model_validate(raw)

    # Apply explicit .env overrides when present
    if ws := os.getenv("WORKSPACE_DIR"):
        cfg.project.workspace_dir = Path(ws)
    if demo := os.getenv("DEMO_VIDEO_PATH"):
        cfg.project.default_video = Path(demo)
    if device := os.getenv("DEVICE"):
        cfg.hardware.device = device
    if max_cpu := os.getenv("MAX_CPU_PERCENT"):
        try:
            cfg.hardware.max_cpu_percent = max(10, min(100, int(max_cpu)))
        except ValueError:
            pass
    if sep_engine := os.getenv("SEPARATE_ENGINE"):
        cfg.stage1_separate.engine = sep_engine.strip().lower()
    if asr_engine := os.getenv("ASR_ENGINE"):
        cfg.stage2_transcribe.asr_engine = asr_engine.strip().lower()
    if model := os.getenv("WHISPER_MODEL"):
        cfg.stage2_transcribe.model_size = model
    if model_id := os.getenv("ZEROTTS_MODEL"):
        cfg.stage4_tts.model_id = model_id
    if tts_device := os.getenv("ZEROTTS_DEVICE"):
        cfg.stage4_tts.device = tts_device.strip().lower()
    if tts_batch := os.getenv("ZEROTTS_BATCH_SIZE"):
        try:
            cfg.stage4_tts.batch_size = max(1, min(64, int(tts_batch)))
        except ValueError:
            pass
    if voice := os.getenv("ZEROTTS_VOICE"):
        cfg.stage4_tts.voice = voice

    apply_cpu_limits(cfg)
    return cfg


def compute_max_cpu_threads(cfg: AppConfig) -> int:
    """Compute max CPU threads from `hardware.max_cpu_percent` (e.g. 80% of 4 cores -> 3)."""
    total = os.cpu_count() or 4
    pct = max(10, min(100, int(cfg.hardware.max_cpu_percent)))
    if pct >= 100:
        return total
    return max(1, min(total, math.floor(total * (pct / 100.0))))


def apply_cpu_limits(cfg: AppConfig) -> int:
    """Apply OS-level CPU affinity, BELOW_NORMAL priority (Windows), and thread-pool caps."""
    total = os.cpu_count() or 4
    max_threads = compute_max_cpu_threads(cfg)

    for var in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
        os.environ[var] = str(max_threads)

    if sys.platform == "win32":
        try:
            kernel32 = ctypes.windll.kernel32
            kernel32.GetCurrentProcess.restype = ctypes.c_void_p
            kernel32.SetProcessAffinityMask.argtypes = [ctypes.c_void_p, ctypes.c_size_t]
            kernel32.SetProcessAffinityMask.restype = ctypes.c_int
            kernel32.SetPriorityClass.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
            kernel32.SetPriorityClass.restype = ctypes.c_int

            h_proc = kernel32.GetCurrentProcess()
            if max_threads < total:
                # Hard OS-level core cap inherited by child subprocesses (ffmpeg, demucs, etc.)
                affinity_mask = (1 << max_threads) - 1
                kernel32.SetProcessAffinityMask(h_proc, affinity_mask)
            if cfg.hardware.low_priority:
                # BELOW_NORMAL_PRIORITY_CLASS = 0x00004000
                kernel32.SetPriorityClass(h_proc, 0x00004000)
        except Exception:
            pass

    if "torch" in sys.modules:
        try:
            import torch  # type: ignore[import-not-found]

            torch.set_num_threads(max_threads)
        except Exception:
            pass

    return max_threads


def slugify_video_name(video_path: Path) -> str:
    """Create a Windows-safe, URL-friendly workspace slug from a video filename."""
    stem = video_path.stem.strip().lower()
    slug = re.sub(r"[^a-z0-9]+", "_", stem).strip("_")
    return slug or "video"


def get_video_workspace(cfg: AppConfig, video_slug: str) -> Path:
    """Return and ensure the workspace directory for a given video slug."""
    ws_root = cfg.project.workspace_dir
    if not ws_root.is_absolute():
        ws_root = PROJECT_ROOT / ws_root
    target = ws_root / video_slug
    target.mkdir(parents=True, exist_ok=True)
    return target


def check_binary(name: str) -> tuple[bool, str]:
    """Check whether a CLI binary (ffmpeg/ffprobe/rubberband) is on PATH."""
    found = shutil.which(name)
    if not found:
        return False, f"Không tìm thấy `{name}` trong PATH"
    try:
        proc = subprocess.run(
            [found, "-version"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            timeout=10,
        )
        first_line = (proc.stdout or proc.stderr or "").splitlines()
        detail = first_line[0] if first_line else found
        return True, detail
    except Exception as exc:  # pragma: no cover
        return False, f"{found} (lỗi kiểm tra version: {exc})"
