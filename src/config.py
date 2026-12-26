"""Configuration loader, Pydantic schemas, and Windows-safe utilities."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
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
    cuda_compute_type: str = "float16"
    cpu_compute_type: str = "int8"


class Stage1Config(BaseModel):
    model: str = "htdemucs"
    sample_rate: int = 44100
    channels: int = 2
    gpu_segment_sec: int = 5
    gpu_fallback_segments: list[int] = Field(default_factory=lambda: [5, 4, 3])
    shifts: int = 0
    overlap: float = 0.15
    skip_separate_bg_db: float = -18.0


class Stage2Config(BaseModel):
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
    syllables_per_sec: float = 4.2
    min_syllables: int = 3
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
    voice: str = "quangminh"
    cfg_scale: float = 1.0
    audio_temperature: float = 0.8
    silence_thresh_db: float = -42.0
    min_silence_ms: int = 80
    keep_silence_ms: int = 40


class Stage5Config(BaseModel):
    safety_gap_sec: float = 0.15
    max_borrow_sec: float = 0.80
    max_normal_speed: float = 1.25
    max_forced_speed: float = 1.35
    prefer_rubberband: bool = True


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
    if model := os.getenv("WHISPER_MODEL"):
        cfg.stage2_transcribe.model_size = model
    if model_id := os.getenv("ZEROTTS_MODEL"):
        cfg.stage4_tts.model_id = model_id
    if voice := os.getenv("ZEROTTS_VOICE"):
        cfg.stage4_tts.voice = voice

    return cfg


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
