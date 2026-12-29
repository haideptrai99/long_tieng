"""Stage 5: Gap Borrowing, Parallel Pitch-Preserving Time-Stretching & NumPy In-Place Mixing."""

from __future__ import annotations

import json
import math
import shutil
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf
from rich.console import Console
from rich.table import Table

from src.config import AppConfig, compute_max_cpu_threads
from src.stage3_translate import _write_vi_srt, compute_max_syllables, count_vi_syllables
from src.stage4_tts import TTS_RAW_DIRNAME

console = Console()

TTS_SYNCED_DIRNAME = "tts_synced"


def _build_atempo_filter(speed: float) -> str:
    """Build valid FFmpeg atempo filter chain (each filter must be in [0.5, 2.0])."""
    factors: list[float] = []
    remaining = speed
    while remaining > 2.0:
        factors.append(2.0)
        remaining /= 2.0
    while remaining < 0.5:
        factors.append(0.5)
        remaining /= 0.5
    factors.append(remaining)
    return ",".join(f"atempo={f:.6f}" for f in factors)


def _time_stretch_wav(
    src_wav: Path,
    dst_wav: Path,
    speed: float,
    cfg: AppConfig,
) -> str:
    """Stretch WAV duration by `speed` (>1.0 = faster) preserving pitch.

    Uses pyrubberband when rubberband CLI is available, otherwise falls back to FFmpeg atempo.
    """
    if 0.995 <= speed <= 1.005:
        shutil.copy2(src_wav, dst_wav)
        return "none (1.00x)"

    if cfg.stage5_sync.prefer_rubberband and shutil.which("rubberband") is not None:
        try:
            import pyrubberband as pyrb  # type: ignore[import-not-found]

            y, sr = sf.read(str(src_wav))
            y_stretched = pyrb.time_stretch(y, sr, speed)
            sf.write(str(dst_wav), y_stretched, sr, subtype="PCM_16")
            return f"pyrubberband ({speed:.2f}x)"
        except Exception as exc:
            console.print(
                f"[yellow]pyrubberband lỗi ({exc}), fallback sang FFmpeg atempo...[/yellow]"
            )

    atempo_chain = _build_atempo_filter(speed)
    cmd = [
        "ffmpeg",
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-threads",
        "1",
        "-i",
        str(src_wav),
        "-af",
        atempo_chain,
        "-ar",
        str(cfg.stage1_separate.sample_rate),
        "-ac",
        str(cfg.stage1_separate.channels),
        "-acodec",
        "pcm_s16le",
        str(dst_wav),
    ]
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            f"[FFmpeg atempo] Lỗi thoát mã {proc.returncode}:\n{(proc.stderr or '').strip()}"
        )
    return f"ffmpeg-atempo ({speed:.2f}x)"


def _get_audio_duration_sec(wav_path: Path) -> float:
    info = sf.info(str(wav_path))
    return float(info.frames) / float(info.samplerate)


def _match_audio_format(clip: np.ndarray, seg_sr: int, target_sr: int, target_ch: int) -> np.ndarray:
    """Ensure float32 2D array matches target sample rate and channel count."""
    if clip.ndim == 1:
        clip = clip[:, None]
    if seg_sr != target_sr and clip.shape[0] > 0:
        from scipy.signal import resample_poly

        g = math.gcd(target_sr, seg_sr)
        clip = resample_poly(clip, target_sr // g, seg_sr // g, axis=0).astype(np.float32, copy=False)

    cur_ch = clip.shape[1]
    if cur_ch == target_ch:
        return clip
    if cur_ch == 1 and target_ch > 1:
        return np.repeat(clip, target_ch, axis=1)
    if target_ch == 1 and cur_ch > 1:
        return clip.mean(axis=1, keepdims=True)
    if cur_ch > target_ch:
        return clip[:, :target_ch]
    pad = np.zeros((clip.shape[0], target_ch - cur_ch), dtype=np.float32)
    return np.concatenate([clip, pad], axis=1)


def run_stage5(
    workspace_dir: Path,
    cfg: AppConfig,
    *,
    force: bool = False,
) -> dict[str, Path]:
    """Align TTS segments to source timeline with Gap Borrowing, parallel time-stretching & NumPy mixing."""
    translated_json = workspace_dir / "translated_vi.json"
    tts_dir = workspace_dir / TTS_RAW_DIRNAME
    if not translated_json.exists():
        raise FileNotFoundError(f"Không tìm thấy {translated_json}.")
    if not tts_dir.exists():
        raise FileNotFoundError(
            f"Không tìm thấy thư mục {tts_dir}. Hãy chạy Stage 4 (`tts`) trước."
        )

    synced_vocals_path = workspace_dir / "synced_vi_vocals.wav"
    sync_report_path = workspace_dir / "sync_report.json"
    overflow_in_path = workspace_dir / "overflow_in.json"

    if (
        not force
        and synced_vocals_path.exists()
        and sync_report_path.exists()
        and not overflow_in_path.exists()
    ):
        console.print(
            f"[green]Stage 5 đã hoàn thành trước đó (checkpoint tồn tại). Dùng --force để chạy lại.[/green]\n"
            f"  - synced_vi_vocals.wav: {synced_vocals_path}"
        )
        return {
            "synced_vocals": synced_vocals_path,
            "sync_report": sync_report_path,
        }

    t_start = time.perf_counter()

    data = json.loads(translated_json.read_text(encoding="utf-8"))
    segments: list[dict[str, Any]] = sorted(
        data.get("segments", []), key=lambda s: int(s["id"])
    )
    if not segments:
        raise ValueError("translated_vi.json không có segment nào.")

    synced_dir = workspace_dir / TTS_SYNCED_DIRNAME
    synced_dir.mkdir(parents=True, exist_ok=True)

    raw_audio_path = workspace_dir / "raw_audio.wav"
    total_video_sec = (
        _get_audio_duration_sec(raw_audio_path)
        if raw_audio_path.exists()
        else float(segments[-1]["end"]) + 1.0
    )

    s5 = cfg.stage5_sync
    max_retries = cfg.stage3_translate.max_retries

    overflow_items: list[dict[str, Any]] = []
    stretch_jobs: list[dict[str, Any]] = []

    for idx, seg in enumerate(segments):
        seg_id = int(seg["id"])
        t_seg_start = float(seg["start"])
        t_seg_end = float(seg["end"])
        d_orig = max(0.1, t_seg_end - t_seg_start)

        if idx + 1 < len(segments):
            g_next = max(0.0, float(segments[idx + 1]["start"]) - t_seg_end)
        else:
            g_next = max(0.0, total_video_sec - t_seg_end)

        borrow = max(0.0, min(g_next - s5.safety_gap_sec, s5.max_borrow_sec))
        d_max = d_orig + borrow

        src_wav = tts_dir / f"seg_{seg_id:04d}.wav"
        if not src_wav.exists():
            raise FileNotFoundError(
                f"Thiếu file TTS {src_wav}. Hãy chạy Stage 4 (`tts`) trước."
            )

        d_tts = _get_audio_duration_sec(src_wav)
        ratio = d_tts / d_max if d_max > 0 else 1.0
        retry_count = int(seg.get("retry_count", 0))
        dst_wav = synced_dir / f"seg_{seg_id:04d}.wav"

        if d_tts <= d_max:
            orig_ratio = d_tts / d_orig if d_orig > 0 else 1.0
            if orig_ratio < s5.slowdown_trigger_ratio and s5.min_normal_speed < 1.0:
                target_speed = max(s5.min_normal_speed, orig_ratio)
                status = "SLOWED"
            else:
                target_speed = 1.0
                status = "OK"
            target_syl = None
        elif ratio <= s5.max_normal_speed:
            target_speed = ratio
            status = "STRETCHED"
            target_syl = None
        elif retry_count < max_retries:
            cur_syl = count_vi_syllables(str(seg["tts_text"]))
            target_syl = max(
                cfg.stage3_translate.min_syllables,
                min(
                    compute_max_syllables(d_max, cfg),
                    math.floor(cur_syl * (d_max / d_tts) * 0.92),
                ),
            )
            if target_syl >= cur_syl and cur_syl > cfg.stage3_translate.min_syllables:
                target_syl = cur_syl - 1

            overflow_items.append(
                {
                    "id": seg_id,
                    "en": str(seg["en"]),
                    "current_tts_text": str(seg["tts_text"]),
                    "allowed_sec": round(d_max, 2),
                    "actual_audio_sec": round(d_tts, 2),
                    "target_max_syllables": int(target_syl),
                }
            )
            target_speed = min(ratio, s5.max_forced_speed)
            status = "OVERFLOW_RETRY"
        else:
            target_speed = min(ratio, s5.max_forced_speed)
            status = "FORCED_MAX_SPEED"
            target_syl = None

        stretch_jobs.append(
            {
                "seg_id": seg_id,
                "start": t_seg_start,
                "end": t_seg_end,
                "d_orig": d_orig,
                "d_max": d_max,
                "d_tts": d_tts,
                "ratio": ratio,
                "retry_count": retry_count,
                "src_wav": src_wav,
                "dst_wav": dst_wav,
                "target_speed": target_speed,
                "status": status,
                "target_syl": target_syl,
            }
        )

    def _run_stretch(job: dict[str, Any]) -> tuple[str, float]:
        method = _time_stretch_wav(job["src_wav"], job["dst_wav"], job["target_speed"], cfg)
        final_dur = _get_audio_duration_sec(job["dst_wav"])
        return method, final_dur

    max_workers = max(1, compute_max_cpu_threads(cfg))
    if max_workers > 1 and len(stretch_jobs) > 1:
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            stretch_results = list(pool.map(_run_stretch, stretch_jobs))
    else:
        stretch_results = [_run_stretch(j) for j in stretch_jobs]

    report_rows: list[dict[str, Any]] = []
    table = Table(title="Stage 5 Sync Report (Gap Borrowing & Speed)", show_header=True, header_style="bold cyan")
    table.add_column("ID", justify="right")
    table.add_column("D_orig", justify="right")
    table.add_column("D_max", justify="right")
    table.add_column("D_tts", justify="right")
    table.add_column("Ratio", justify="right")
    table.add_column("Action")

    for job, (method, final_dur) in zip(stretch_jobs, stretch_results):
        status = job["status"]
        if status == "OK":
            action_str = f"[green]{method}[/green]"
        elif status == "SLOWED":
            action_str = f"[blue]SLOW {method}[/blue]"
        elif status == "STRETCHED":
            action_str = f"[cyan]{method}[/cyan]"
        elif status == "OVERFLOW_RETRY":
            action_str = f"[yellow]OVERFLOW -> Pass 2 (target <= {job['target_syl']} âm tiết)[/yellow]"
        else:
            action_str = f"[magenta]FORCED {method}[/magenta]"

        # Smart placement: slightly nudge start if audio is still shorter than d_orig
        actual_start = job["start"]
        if final_dur < job["d_orig"] and s5.max_center_shift_sec > 0:
            shift = min(s5.max_center_shift_sec, (job["d_orig"] - final_dur) * 0.30)
            actual_start = job["start"] + shift
        actual_end = actual_start + final_dur

        report_rows.append(
            {
                "id": job["seg_id"],
                "start": job["start"],
                "end": job["end"],
                "actual_start": round(actual_start, 3),
                "actual_end": round(actual_end, 3),
                "d_orig": round(job["d_orig"], 3),
                "d_max": round(job["d_max"], 3),
                "d_tts": round(job["d_tts"], 3),
                "d_synced": round(final_dur, 3),
                "ratio": round(job["ratio"], 3),
                "fill_ratio": round(final_dur / job["d_orig"], 3) if job["d_orig"] > 0 else 1.0,
                "retry_count": job["retry_count"],
                "status": status,
                "synced_file": job["dst_wav"].name,
            }
        )
        table.add_row(
            str(job["seg_id"]),
            f"{job['d_orig']:.2f}s",
            f"{job['d_max']:.2f}s",
            f"{job['d_tts']:.2f}s",
            f"{job['ratio']:.2f}x",
            action_str,
        )

    console.print(table)

    # Assemble synced_vi_vocals.wav via single pre-allocated NumPy float32 buffer (O(total_samples))
    sr = cfg.stage1_separate.sample_rate
    ch = cfg.stage1_separate.channels
    max_end_sec = max(
        total_video_sec,
        float(segments[-1]["end"]) + 0.5,
        max((row["actual_end"] for row in report_rows), default=0.0) + 0.1,
    )
    canvas_samples = max(1, int(math.ceil(max_end_sec * sr)))
    canvas = np.zeros((canvas_samples, ch), dtype=np.float32)

    for row in report_rows:
        seg_wav = synced_dir / row["synced_file"]
        clip, seg_sr = sf.read(str(seg_wav), dtype="float32", always_2d=True)
        if clip.size == 0:
            continue
        clip = _match_audio_format(clip, int(seg_sr), sr, ch)
        pos = max(0, int(round(float(row["actual_start"]) * sr)))
        end = pos + clip.shape[0]
        if end > canvas.shape[0]:
            extra = np.zeros((end - canvas.shape[0], ch), dtype=np.float32)
            canvas = np.concatenate([canvas, extra], axis=0)
        canvas[pos:end] += clip

    np.clip(canvas, -1.0, 1.0, out=canvas)
    sf.write(str(synced_vocals_path), canvas, sr, subtype="PCM_16")

    # Sync vi.srt timestamps to match actual dubbed audio timeline
    if s5.sync_vi_srt:
        vi_text_by_id = {int(seg["id"]): str(seg.get("vi_text", seg.get("tts_text", ""))) for seg in segments}
        synced_srt_segs: list[dict[str, Any]] = []
        for idx, row in enumerate(report_rows):
            s_start = float(row["actual_start"])
            s_end = float(row["actual_end"]) + 0.12
            if idx + 1 < len(report_rows):
                next_start = float(report_rows[idx + 1]["actual_start"])
                s_end = min(s_end, max(s_start + 0.2, next_start - 0.05))
            synced_srt_segs.append(
                {
                    "id": row["id"],
                    "start": round(s_start, 3),
                    "end": round(s_end, 3),
                    "vi_text": vi_text_by_id.get(int(row["id"]), ""),
                }
            )
        _write_vi_srt(synced_srt_segs, workspace_dir / "vi.srt")

    sync_report_path.write_text(
        json.dumps(
            {
                "total_video_sec": round(total_video_sec, 3),
                "overflow_count": len(overflow_items),
                "segments": report_rows,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    outputs: dict[str, Path] = {
        "synced_vocals": synced_vocals_path,
        "sync_report": sync_report_path,
    }

    elapsed = time.perf_counter() - t_start
    if overflow_items:
        overflow_in_path.write_text(
            json.dumps({"retry_segments": overflow_items}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        outputs["overflow_in"] = overflow_in_path
        console.print(
            f"[bold yellow]Phát hiện {len(overflow_items)} segment tràn giờ (R > {s5.max_normal_speed}x) ({elapsed:.2f}s)![/bold yellow]\n"
            f"  - Đã xuất: {overflow_in_path}\n"
            f"  - Hãy dùng Gemini Helium Low + `prompts/stage3_condense.md` rút gọn ra `overflow_out.json`, "
            f"sau đó chạy: `apply-overflow` -> `tts` -> `sync --force`."
        )
    else:
        if overflow_in_path.exists():
            overflow_in_path.unlink(missing_ok=True)
        console.print(
            f"[bold green]Stage 5 hoàn thành trong {elapsed:.2f}s (0 overflow)![/bold green]\n"
            f"  - synced_vi_vocals.wav: {synced_vocals_path}\n"
            f"  - sync_report.json:     {sync_report_path}"
        )

    return outputs
