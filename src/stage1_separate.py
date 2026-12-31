"""Stage 1: Vocal & BGM Separation (FFmpeg + Chunked Demucs htdemucs with 4GB VRAM / 16GB RAM optimization)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf
from rich.console import Console

from src.config import AppConfig, compute_max_cpu_threads
from src.stage1_demucs_rs import run_demucs_rs_single_file

console = Console()


def _format_mmss(sec: float) -> str:
    total = max(0, int(round(sec)))
    m, s = divmod(total, 60)
    return f"{m:02d}:{s:02d}"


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
    """Verify CUDA availability AND kernel compatibility (e.g. GTX 1050 Ti sm_61)."""
    try:
        import torch  # type: ignore[import-not-found]

        if not torch.cuda.is_available():
            return False, "", 0.0
        name = torch.cuda.get_device_name(0)
        vram_gb = torch.cuda.get_device_properties(0).total_memory / (1024**3)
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
    if vram_gb <= 4.5:
        segments = [min(sec, 5) for sec in segments]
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


def _run_demucs_single_file(
    input_wav: Path,
    out_vocals: Path,
    out_no_vocals: Path,
    tmp_dir: Path,
    cfg: AppConfig,
    attempts: list[tuple[str, int | None]],
    *,
    sub_env: dict[str, str],
    label: str = "",
) -> tuple[str, int | None]:
    """Run Demucs on a single WAV file with anti-OOM fallback, moving outputs to target paths."""
    s1 = cfg.stage1_separate
    model_name = s1.model
    last_error: Exception | None = None

    for device, seg_sec in attempts:
        if tmp_dir.exists():
            shutil.rmtree(tmp_dir, ignore_errors=True)
        tmp_dir.mkdir(parents=True, exist_ok=True)

        seg_label = f", segment={seg_sec}s" if seg_sec is not None else ""
        prefix = f"{label} · " if label else ""
        console.print(
            f"[cyan]Stage 1.2:[/cyan] {prefix}Chạy Demucs ([bold]{model_name}[/bold]) "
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
            str(tmp_dir),
        ]
        if seg_sec is not None:
            cmd.extend(["--segment", str(seg_sec)])
        cmd.append(str(input_wav))

        try:
            _run_subprocess(cmd, f"Demucs ({device}{seg_label})", env=sub_env)
            stem_dir = tmp_dir / model_name / input_wav.stem
            src_vocals = stem_dir / "vocals.wav"
            src_no_vocals = stem_dir / "no_vocals.wav"
            if not src_vocals.exists() or not src_no_vocals.exists():
                raise FileNotFoundError(
                    f"Demucs chạy xong nhưng không tìm thấy file tách tại: {stem_dir}"
                )
            shutil.move(str(src_vocals), str(out_vocals))
            shutil.move(str(src_no_vocals), str(out_no_vocals))
            shutil.rmtree(tmp_dir, ignore_errors=True)
            return device, seg_sec
        except RuntimeError as exc:
            last_error = exc
            err_lower = str(exc).lower()
            is_oom = "out of memory" in err_lower or "cuda" in err_lower
            if device == "cuda" and is_oom:
                console.print(
                    f"[yellow]Demucs tràn VRAM hoặc lỗi CUDA với segment={seg_sec}s. "
                    f"Tự động giảm segment / fallback bước tiếp theo...[/yellow]"
                )
                continue
            raise

    assert last_error is not None
    raise last_error


def _plan_chunks(total_frames: int, step_samples: int, ov_samples: int) -> list[tuple[int, int]]:
    """Split [0, total_frames) into overlapping chunks with exact coverage and no tiny trailing sliver."""
    chunks: list[tuple[int, int]] = []
    start = 0
    while start < total_frames:
        if start + step_samples + ov_samples >= total_frames:
            chunks.append((start, total_frames))
            break
        chunks.append((start, start + step_samples + ov_samples))
        start += step_samples
    return chunks


def _merge_chunks_streaming(
    chunk_paths: list[Path],
    out_path: Path,
    *,
    sr: int,
    ch: int,
    ov_samples: int,
) -> None:
    """Merge overlapping WAV chunks via streaming write with linear crossfade (< 50 MB RAM)."""
    prev_tail: np.ndarray | None = None
    with sf.SoundFile(str(out_path), mode="w", samplerate=sr, channels=ch, subtype="PCM_16") as out_sf:
        for idx, cp in enumerate(chunk_paths):
            data, _ = sf.read(str(cp), dtype="float32", always_2d=True)
            if prev_tail is not None:
                n_ov = min(len(prev_tail), len(data))
                if n_ov > 0:
                    fade_in = np.linspace(0.0, 1.0, n_ov, dtype=np.float32)[:, None]
                    blended = prev_tail[:n_ov] * (1.0 - fade_in) + data[:n_ov] * fade_in
                    out_sf.write(np.clip(blended, -1.0, 1.0))
                if len(prev_tail) > n_ov:
                    out_sf.write(np.clip(prev_tail[n_ov:], -1.0, 1.0))
                body = data[n_ov:]
            else:
                body = data

            is_last = idx == len(chunk_paths) - 1
            if not is_last and ov_samples > 0 and len(body) > ov_samples:
                out_sf.write(np.clip(body[:-ov_samples], -1.0, 1.0))
                prev_tail = body[-ov_samples:].copy()
            elif not is_last and ov_samples > 0:
                prev_tail = body.copy()
            else:
                if len(body) > 0:
                    out_sf.write(np.clip(body, -1.0, 1.0))
                prev_tail = None


def run_stage1(
    video_path: Path,
    workspace_dir: Path,
    cfg: AppConfig,
    *,
    engine: str | None = None,
    skip_separate: bool = False,
    force: bool = False,
    cancel_event: threading.Event | None = None,
) -> dict[str, Path]:
    """Extract stereo 44.1kHz WAV and separate vocals/no_vocals using Demucs-RS or PyTorch Demucs."""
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
    requested_engine = (engine or s1.engine or "demucs_rs").strip().lower()
    if requested_engine not in {"demucs_rs", "demucs_py", "auto"}:
        console.print(
            f"[yellow]Stage 1 engine không hợp lệ '{requested_engine}', dùng mặc định 'demucs_rs'.[/yellow]"
        )
        requested_engine = "demucs_rs"
    use_demucs_rs = requested_engine in {"demucs_rs", "auto"} and cfg.hardware.device.strip().lower() != "cpu"

    meta: dict[str, Any] = {
        "video_path": str(video_path.resolve()),
        "skip_separate": skip_separate,
        "engine_requested": requested_engine,
        "engine_used": "none",
        "model": s1.model,
        "device_used": "none",
        "segment_sec": None,
        "chunked": False,
        "chunk_count": 1,
        "chunk_sec": s1.chunk_sec,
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
        audio_info = sf.info(str(raw_audio_path))
        sr = int(audio_info.samplerate)
        ch = int(audio_info.channels)
        total_frames = int(audio_info.frames)
        total_sec = float(total_frames) / float(sr)

        attempts: list[tuple[str, int | None]] | None = None
        sub_env = os.environ.copy()
        sub_env.setdefault("PYTORCH_CUDA_ALLOC_CONF", "max_split_size_mb:128")

        def _get_py_attempts() -> list[tuple[str, int | None]]:
            nonlocal attempts
            if attempts is None:
                attempts = _build_demucs_attempts(cfg)
            return attempts

        def _separate_one(
            in_wav: Path,
            out_voc: Path,
            out_bg: Path,
            tmp_dir: Path,
            *,
            active_attempts: list[tuple[str, int | None]] | None = None,
            label: str = "",
        ) -> tuple[str, str, int | None]:
            nonlocal use_demucs_rs
            if use_demucs_rs:
                try:
                    rs_dev = run_demucs_rs_single_file(
                        in_wav,
                        out_voc,
                        out_bg,
                        tmp_dir,
                        cfg,
                        cancel_event=cancel_event,
                        label=label,
                    )
                    return "demucs_rs", rs_dev, None
                except InterruptedError:
                    raise
                except Exception as exc:
                    console.print(
                        f"[yellow]Demucs-RS gặp lỗi ({exc}). "
                        f"Tự động fallback sang Demucs PyTorch (CUDA/CPU)...[/yellow]"
                    )
                    use_demucs_rs = False

            py_attempts = active_attempts if active_attempts is not None else _get_py_attempts()
            dev, seg = _run_demucs_single_file(
                in_wav,
                out_voc,
                out_bg,
                tmp_dir,
                cfg,
                py_attempts,
                sub_env=sub_env,
                label=label,
            )
            return "demucs_py", dev, seg

        if total_sec <= float(s1.chunk_sec):
            demucs_tmp_dir = workspace_dir / "_demucs_tmp"
            used_engine, used_device, used_segment = _separate_one(
                raw_audio_path,
                vocals_path,
                no_vocals_path,
                demucs_tmp_dir,
            )
            meta["engine_used"] = used_engine
            meta["device_used"] = used_device
            meta["segment_sec"] = used_segment
        else:
            # Chunked Demucs to prevent RAM exhaustion on long videos (> chunk_sec)
            step_samples = max(1, int(round(s1.chunk_sec * sr)))
            ov_samples = max(0, min(step_samples // 4, int(round(s1.chunk_overlap_sec * sr))))
            chunks = _plan_chunks(total_frames, step_samples, ov_samples)
            chunks_dir = workspace_dir / "_demucs_chunks"
            if force and chunks_dir.exists():
                shutil.rmtree(chunks_dir, ignore_errors=True)
            chunks_dir.mkdir(parents=True, exist_ok=True)

            console.print(
                f"[cyan]Stage 1.2 (Chunked Demucs):[/cyan] Video dài [bold]{_format_mmss(total_sec)}[/bold] "
                f"(> {s1.chunk_sec}s) — tự động chia thành [bold]{len(chunks)} chunks[/bold] "
                f"({s1.chunk_sec}s/chunk, overlap {s1.chunk_overlap_sec}s) để giữ RAM an toàn (~2 GB)."
            )

            vocal_chunks: list[Path] = []
            bg_chunks: list[Path] = []
            active_attempts: list[tuple[str, int | None]] | None = None
            used_engine = "demucs_rs" if use_demucs_rs else "demucs_py"
            used_device = "cpu"
            used_segment: int | None = None

            with sf.SoundFile(str(raw_audio_path), mode="r") as raw_sf:
                for idx, (start_f, end_f) in enumerate(chunks, start=1):
                    if cancel_event is not None and cancel_event.is_set():
                        raise InterruptedError("Job đã bị hủy giữa chừng ở Stage 1 (các chunk đã xong được giữ lại).")

                    c_in = chunks_dir / f"chunk_{idx:03d}_in.wav"
                    c_voc = chunks_dir / f"chunk_{idx:03d}_vocals.wav"
                    c_bg = chunks_dir / f"chunk_{idx:03d}_no_vocals.wav"
                    c_tmp = chunks_dir / f"_tmp_{idx:03d}"

                    span_label = f"Chunk {idx}/{len(chunks)} ({_format_mmss(start_f / sr)}–{_format_mmss(end_f / sr)})"
                    if not force and c_voc.exists() and c_bg.exists():
                        console.print(f"[green]  ✓ {span_label}: dùng checkpoint có sẵn.[/green]")
                        vocal_chunks.append(c_voc)
                        bg_chunks.append(c_bg)
                        continue

                    t_c0 = time.perf_counter()
                    raw_sf.seek(start_f)
                    chunk_audio = raw_sf.read(end_f - start_f, dtype="int16", always_2d=True)
                    sf.write(str(c_in), chunk_audio, sr, subtype="PCM_16")
                    del chunk_audio

                    try:
                        used_engine, used_device, used_segment = _separate_one(
                            c_in,
                            c_voc,
                            c_bg,
                            c_tmp,
                            active_attempts=active_attempts,
                            label=span_label,
                        )
                    finally:
                        c_in.unlink(missing_ok=True)

                    # Reuse the winning PyTorch (device, segment) first for subsequent chunks
                    if used_engine == "demucs_py":
                        if active_attempts is None:
                            active_attempts = list(_get_py_attempts())
                        winner = (used_device, used_segment)
                        if winner in active_attempts and active_attempts[0] != winner:
                            active_attempts = [winner] + [a for a in active_attempts if a != winner]

                    console.print(
                        f"[green]  ✓ {span_label} hoàn thành trong {time.perf_counter() - t_c0:.1f}s "
                        f"(engine={used_engine}, device={used_device}, segment={used_segment})[/green]"
                    )
                    vocal_chunks.append(c_voc)
                    bg_chunks.append(c_bg)

            console.print(
                f"[cyan]Stage 1.3:[/cyan] Ghép streaming {len(chunks)} chunks (crossfade {s1.chunk_overlap_sec}s)..."
            )
            _merge_chunks_streaming(vocal_chunks, vocals_path, sr=sr, ch=ch, ov_samples=ov_samples)
            _merge_chunks_streaming(bg_chunks, no_vocals_path, sr=sr, ch=ch, ov_samples=ov_samples)
            shutil.rmtree(chunks_dir, ignore_errors=True)

            meta["engine_used"] = used_engine
            meta["device_used"] = used_device
            meta["segment_sec"] = used_segment
            meta["chunked"] = True
            meta["chunk_count"] = len(chunks)

    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    console.print(
        f"[bold green]Stage 1 hoàn thành![/bold green] "
        f"(engine={meta['engine_used']}, device={meta['device_used']}, segment={meta['segment_sec']}, chunks={meta['chunk_count']})\n"
        f"  - vocals.wav:    {vocals_path}\n"
        f"  - no_vocals.wav: {no_vocals_path}"
    )
    return {
        "raw_audio": raw_audio_path,
        "vocals": vocals_path,
        "no_vocals": no_vocals_path,
        "meta": meta_path,
    }
