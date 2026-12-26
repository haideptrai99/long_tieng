"""Stage 5: Gap Borrowing, Pitch-Preserving Time-Stretching & Overflow Detection."""

from __future__ import annotations

import json
import math
import shutil
import subprocess
from pathlib import Path
from typing import Any

import soundfile as sf
from pydub import AudioSegment
from rich.console import Console
from rich.table import Table

from src.config import AppConfig
from src.stage3_translate import compute_max_syllables, count_vi_syllables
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
    if speed <= 1.005:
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


def run_stage5(
    workspace_dir: Path,
    cfg: AppConfig,
    *,
    force: bool = False,
) -> dict[str, Path]:
    """Align TTS segments to source timeline with Gap Borrowing, time-stretching & overflow export."""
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
    report_rows: list[dict[str, Any]] = []

    table = Table(title="Stage 5 Sync Report (Gap Borrowing & Speed)", show_header=True, header_style="bold cyan")
    table.add_column("ID", justify="right")
    table.add_column("D_orig", justify="right")
    table.add_column("D_max", justify="right")
    table.add_column("D_tts", justify="right")
    table.add_column("Ratio", justify="right")
    table.add_column("Action")

    for idx, seg in enumerate(segments):
        seg_id = int(seg["id"])
        t_start = float(seg["start"])
        t_end = float(seg["end"])
        d_orig = max(0.1, t_end - t_start)

        if idx + 1 < len(segments):
            g_next = max(0.0, float(segments[idx + 1]["start"]) - t_end)
        else:
            g_next = max(0.0, total_video_sec - t_end)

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
            method = _time_stretch_wav(src_wav, dst_wav, 1.0, cfg)
            status = "OK"
            action_str = f"[green]{method}[/green]"
        elif ratio <= s5.max_normal_speed:
            method = _time_stretch_wav(src_wav, dst_wav, ratio, cfg)
            status = "STRETCHED"
            action_str = f"[cyan]{method}[/cyan]"
        elif retry_count < max_retries:
            # Flag for Pass 2 Overflow Condensing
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
            # Also produce temporary forced-speed file so preview is possible if needed
            forced_speed = min(ratio, s5.max_forced_speed)
            _time_stretch_wav(src_wav, dst_wav, forced_speed, cfg)
            status = "OVERFLOW_RETRY"
            action_str = f"[yellow]OVERFLOW -> Pass 2 (target <= {target_syl} âm tiết)[/yellow]"
        else:
            forced_speed = min(ratio, s5.max_forced_speed)
            method = _time_stretch_wav(src_wav, dst_wav, forced_speed, cfg)
            status = "FORCED_MAX_SPEED"
            action_str = f"[magenta]FORCED {method}[/magenta]"

        final_dur = _get_audio_duration_sec(dst_wav)
        report_rows.append(
            {
                "id": seg_id,
                "start": t_start,
                "end": t_end,
                "d_orig": round(d_orig, 3),
                "d_max": round(d_max, 3),
                "d_tts": round(d_tts, 3),
                "d_synced": round(final_dur, 3),
                "ratio": round(ratio, 3),
                "retry_count": retry_count,
                "status": status,
                "synced_file": dst_wav.name,
            }
        )
        table.add_row(
            str(seg_id),
            f"{d_orig:.2f}s",
            f"{d_max:.2f}s",
            f"{d_tts:.2f}s",
            f"{ratio:.2f}x",
            action_str,
        )

    console.print(table)

    # Assemble synced_vi_vocals.wav on a silent canvas matching original video duration
    sr = cfg.stage1_separate.sample_rate
    ch = cfg.stage1_separate.channels
    canvas_ms = int(round(max(total_video_sec, float(segments[-1]["end"]) + 0.5) * 1000))
    canvas = AudioSegment.silent(duration=canvas_ms, frame_rate=sr).set_channels(ch).set_sample_width(2)

    for row in report_rows:
        seg_wav = synced_dir / row["synced_file"]
        clip = (
            AudioSegment.from_wav(str(seg_wav))
            .set_frame_rate(sr)
            .set_channels(ch)
            .set_sample_width(2)
        )
        pos_ms = max(0, int(round(float(row["start"]) * 1000)))
        if pos_ms + len(clip) > len(canvas):
            extra = (pos_ms + len(clip)) - len(canvas)
            canvas += AudioSegment.silent(duration=extra, frame_rate=sr).set_channels(ch).set_sample_width(2)
        canvas = canvas.overlay(clip, position=pos_ms)

    canvas.export(str(synced_vocals_path), format="wav")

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

    if overflow_items:
        overflow_in_path.write_text(
            json.dumps({"retry_segments": overflow_items}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        outputs["overflow_in"] = overflow_in_path
        console.print(
            f"[bold yellow]Phát hiện {len(overflow_items)} segment tràn giờ (R > {s5.max_normal_speed}x)![/bold yellow]\n"
            f"  - Đã xuất: {overflow_in_path}\n"
            f"  - Hãy dùng Gemini Helium Low + `prompts/stage3_condense.md` rút gọn ra `overflow_out.json`, "
            f"sau đó chạy: `apply-overflow` -> `tts` -> `sync --force`."
        )
    else:
        if overflow_in_path.exists():
            overflow_in_path.unlink(missing_ok=True)
        console.print(
            f"[bold green]Stage 5 hoàn thành (0 overflow)![/bold green]\n"
            f"  - synced_vi_vocals.wav: {synced_vocals_path}\n"
            f"  - sync_report.json:     {sync_report_path}"
        )

    return outputs
