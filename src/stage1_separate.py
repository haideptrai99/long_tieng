"""Stage 1: Vocal & BGM Separation (FFmpeg + Demucs htdemucs with 4GB VRAM GPU optimization)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from rich.console import Console

from src.config import AppConfig, compute_max_cpu_threads

console = Console()


def _run_subprocess(
    cmd: list[str],
    step_name: str,
    *,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run a subprocess command on Windows with UTF-8 output capture and clear error reporting."""
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        env=env,
    )
    if proc.returncode != 0:
        err_msg = (proc.stderr or "").strip() or (proc.stdout or "").strip()
        raise RuntimeError(
            f"[{step_name}] Lỗi thoát mã {proc.returncode}.\n"
            f"Lệnh: {' '.join(cmd)}\n"
            f"Stderr:\n{err_msg}"
        )
    return proc


def _probe_cuda_gpu() -> tuple[bool, str, float]:
    """Verify CUDA availability AND kernel compatibility (e.g. GTX 1050 Ti sm_61).

    Returns:
        (usable, gpu_name, vram_gb)
    """
    try:
        import torch  # type: ignore[import-not-found]

        if not torch.cuda.is_available():
            return False, "", 0.0
        name = torch.cuda.get_device_name(0)
        vram_gb = torch.cuda.get_device_properties(0).total_memory / (1024**3)
        # Smoke test actual CUDA kernel execution on device 0
        x = torch.zeros(1, device="cuda")
        _ = (x + 1).item()
        del x
        torch.cuda.empty_cache()
        return True, name, vram_gb
    except Exception as exc:
        console.print(f"[yellow]CUDA không khả dụng hoặc không tương thích kernel: {exc}[/yellow]")
        return False, "", 0.0


def _build_demucs_attempts(cfg: AppConfig) -> list[tuple[str, int | None]]:
    """Build ordered (device, segment_sec) attempts with progressive low-VRAM anti-OOM fallback."""
    pref = cfg.hardware.device.strip().lower()
    if pref == "cpu":
        return [("cpu", None)]

    cuda_ok, gpu_name, vram_gb = _probe_cuda_gpu()
    if not cuda_ok:
        return [("cpu", None)]

    s1 = cfg.stage1_separate
    segments = list(s1.gpu_fallback_segments) or [s1.gpu_segment_sec]
    # For <= 4.5 GB VRAM GPUs (e.g., GTX 1050 Ti 4GB), cap max segment at 5s to avoid OOM
    if vram_gb <= 4.5:
        segments = [min(sec, 5) for sec in segments]
    # Deduplicate preserving descending order
    dedup_segments: list[int] = []
    for sec in segments:
        if sec not in dedup_segments and sec >= 2:
            dedup_segments.append(sec)

    console.print(
        f"[green]Phát hiện GPU CUDA:[/green] [bold]{gpu_name}[/bold] ({vram_gb:.1f} GB VRAM) "
        f"— kích hoạt chế độ chống tràn VRAM (`--segment` fallback: {dedup_segments}s)."
    )
    attempts: list[tuple[str, int | None]] = [("cuda", sec) for sec in dedup_segments]
    attempts.append(("cpu", None))
    return attempts


def extract_raw_audio(
    video_path: Path,
    raw_audio_path: Path,
    cfg: AppConfig,
    *,
    force: bool = False,
) -> Path:
    """Extract stereo 44.1kHz PCM WAV audio from input video using FFmpeg."""
    if raw_audio_path.exists() and not force:
        console.print(f"[dim]Đã có raw audio, bỏ qua bước tách FFmpeg:[/dim] {raw_audio_path}")
        return raw_audio_path

    sr = str(cfg.stage1_separate.sample_rate)
    channels = str(cfg.stage1_separate.channels)
    cmd = [
        "ffmpeg",
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-threads",
        str(compute_max_cpu_threads(cfg)),
        "-i",
        str(video_path),
        "-vn",
        "-acodec",
        "pcm_s16le",
        "-ar",
        sr,
        "-ac",
        channels,
        str(raw_audio_path),
    ]
    console.print(f"[cyan]Stage 1.1:[/cyan] Trích xuất audio WAV ({sr}Hz, {channels}ch) bằng FFmpeg...")
    _run_subprocess(cmd, "FFmpeg extract audio")
    return raw_audio_path


def run_stage1(
    video_path: Path,
    workspace_dir: Path,
    cfg: AppConfig,
    *,
    skip_separate: bool = False,
    force: bool = False,
) -> dict[str, Path]:
    """Extract stereo 44.1kHz WAV and separate vocals/no_vocals using Demucs."""
    if not video_path.exists():
        raise FileNotFoundError(f"Không tìm thấy file video đầu vào: {video_path}")

    workspace_dir.mkdir(parents=True, exist_ok=True)
    raw_audio_path = workspace_dir / "raw_audio.wav"
    vocals_path = workspace_dir / "vocals.wav"
    no_vocals_path = workspace_dir / "no_vocals.wav"
    meta_path = workspace_dir / "stage1_meta.json"

    if (
        not force
        and raw_audio_path.exists()
        and vocals_path.exists()
        and no_vocals_path.exists()
        and meta_path.exists()
    ):
        console.print(
            f"[green]Stage 1 đã hoàn thành trước đó (checkpoint tồn tại). Dùng --force để chạy lại.[/green]\n"
            f"  - vocals: {vocals_path}\n"
            f"  - no_vocals: {no_vocals_path}"
        )
        return {
            "raw_audio": raw_audio_path,
            "vocals": vocals_path,
            "no_vocals": no_vocals_path,
            "meta": meta_path,
        }

    extract_raw_audio(video_path, raw_audio_path, cfg, force=force)

    s1 = cfg.stage1_separate
    meta: dict[str, Any] = {
        "video_path": str(video_path.resolve()),
        "skip_separate": skip_separate,
        "model": s1.model,
        "device_used": "none",
        "segment_sec": None,
        "skip_separate_bg_db": s1.skip_separate_bg_db,
    }

    if skip_separate:
        console.print(
            f"[yellow]Stage 1.2:[/yellow] Bỏ qua Demucs (--skip-separate). "
            f"Stage 6 sẽ tự động hạ track gốc xuống {s1.skip_separate_bg_db} dB."
        )
        shutil.copy2(raw_audio_path, vocals_path)
        shutil.copy2(raw_audio_path, no_vocals_path)
    else:
        model_name = s1.model
        demucs_tmp_dir = workspace_dir / "_demucs_tmp"
        if demucs_tmp_dir.exists():
            shutil.rmtree(demucs_tmp_dir, ignore_errors=True)
        demucs_tmp_dir.mkdir(parents=True, exist_ok=True)

        attempts = _build_demucs_attempts(cfg)
        last_error: Exception | None = None
        used_device = "cpu"
        used_segment: int | None = None

        # Prevent CUDA memory fragmentation on 4GB VRAM GPUs (Windows-compatible setting)
        sub_env = os.environ.copy()
        sub_env.setdefault("PYTORCH_CUDA_ALLOC_CONF", "max_split_size_mb:128")

        for device, seg_sec in attempts:
            seg_label = f", segment={seg_sec}s" if seg_sec is not None else ""
            console.print(
                f"[cyan]Stage 1.2:[/cyan] Chạy Demucs ([bold]{model_name}[/bold]) "
                f"trên [bold]{device}[/bold] (shifts={s1.shifts}, overlap={s1.overlap}{seg_label})..."
            )
            cmd = [
                sys.executable,
                "-m",
                "demucs",
                "--two-stems=vocals",
                "-n",
                model_name,
                "-d",
                device,
                "--shifts",
                str(s1.shifts),
                "--overlap",
                str(s1.overlap),
                "-j",
                "1",
                "-o",
                str(demucs_tmp_dir),
            ]
            if seg_sec is not None:
                cmd.extend(["--segment", str(seg_sec)])
            cmd.append(str(raw_audio_path))

            try:
                _run_subprocess(cmd, f"Demucs ({device}{seg_label})", env=sub_env)
                used_device = device
                used_segment = seg_sec
                last_error = None
                break
            except RuntimeError as exc:
                last_error = exc
                err_lower = str(exc).lower()
                is_oom = "out of memory" in err_lower or "cuda" in err_lower
                if device == "cuda" and is_oom:
                    console.print(
                        f"[yellow]Demucs tràn VRAM hoặc lỗi CUDA với segment={seg_sec}s. "
                        f"Tự động giảm segment / fallback bước tiếp theo...[/yellow]"
                    )
                    shutil.rmtree(demucs_tmp_dir, ignore_errors=True)
                    demucs_tmp_dir.mkdir(parents=True, exist_ok=True)
                    continue
                raise

        if last_error is not None:
            raise last_error

        stem_dir = demucs_tmp_dir / model_name / raw_audio_path.stem
        src_vocals = stem_dir / "vocals.wav"
        src_no_vocals = stem_dir / "no_vocals.wav"
        if not src_vocals.exists() or not src_no_vocals.exists():
            raise FileNotFoundError(
                f"Demucs chạy xong nhưng không tìm thấy file tách tại: {stem_dir}"
            )

        shutil.move(str(src_vocals), str(vocals_path))
        shutil.move(str(src_no_vocals), str(no_vocals_path))
        shutil.rmtree(demucs_tmp_dir, ignore_errors=True)
        meta["device_used"] = used_device
        meta["segment_sec"] = used_segment

    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    console.print(
        f"[bold green]Stage 1 hoàn thành![/bold green] (device={meta['device_used']}, segment={meta['segment_sec']})\n"
        f"  - vocals.wav:    {vocals_path}\n"
        f"  - no_vocals.wav: {no_vocals_path}"
    )
    return {
        "raw_audio": raw_audio_path,
        "vocals": vocals_path,
        "no_vocals": no_vocals_path,
        "meta": meta_path,
    }
