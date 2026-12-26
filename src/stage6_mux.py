"""Stage 6: Loudnorm, Auto-Ducking (sidechaincompress) & Video Muxing (-c:v copy)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from rich.console import Console

from src.config import AppConfig, compute_max_cpu_threads

console = Console()


def _run_ffmpeg(cmd: list[str], step_name: str) -> None:
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if proc.returncode != 0:
        err = (proc.stderr or "").strip() or (proc.stdout or "").strip()
        raise RuntimeError(
            f"[{step_name}] FFmpeg lỗi mã {proc.returncode}.\n"
            f"Lệnh: {' '.join(cmd)}\n"
            f"Stderr:\n{err}"
        )


def run_stage6(
    video_path: Path,
    workspace_dir: Path,
    cfg: AppConfig,
    *,
    skip_separate: bool = False,
    embed_sub: bool | None = None,
    force: bool = False,
) -> Path:
    """Mix synced Vietnamese vocals with background audio (Auto-Ducking) and mux into final MP4."""
    if not video_path.exists():
        raise FileNotFoundError(f"Không tìm thấy video gốc: {video_path}")

    synced_vocals = workspace_dir / "synced_vi_vocals.wav"
    no_vocals = workspace_dir / "no_vocals.wav"
    vi_srt = workspace_dir / "vi.srt"
    meta_path = workspace_dir / "stage1_meta.json"
    output_mp4 = workspace_dir / "video_vidub.mp4"

    if not synced_vocals.exists():
        raise FileNotFoundError(
            f"Không tìm thấy {synced_vocals}. Hãy chạy Stage 5 (`sync`) trước."
        )
    if not no_vocals.exists():
        raise FileNotFoundError(
            f"Không tìm thấy {no_vocals}. Hãy chạy Stage 1 (`separate`) trước."
        )

    if not force and output_mp4.exists():
        console.print(
            f"[green]Stage 6 đã hoàn thành trước đó (checkpoint tồn tại). Dùng --force để xuất lại.[/green]\n"
            f"  - video_vidub.mp4: {output_mp4}"
        )
        return output_mp4

    # Auto-detect skip_separate from Stage 1 metadata if not explicitly passed
    effective_skip_sep = skip_separate
    if not effective_skip_sep and meta_path.exists():
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            effective_skip_sep = bool(meta.get("skip_separate", False))
        except Exception:
            pass

    s6 = cfg.stage6_mux
    do_embed_sub = s6.embed_soft_sub if embed_sub is None else embed_sub
    use_sub = do_embed_sub and vi_srt.exists()

    # Build FFmpeg filter_complex:
    # Input 0: original video
    # Input 1: synced_vi_vocals.wav
    # Input 2: no_vocals.wav
    # Input 3 (optional): vi.srt
    bg_chain = (
        f"[2:a]volume={cfg.stage1_separate.skip_separate_bg_db}dB[bg_in]"
        if effective_skip_sep
        else "[2:a]anull[bg_in]"
    )

    filter_complex = (
        f"[1:a]loudnorm=I={s6.target_lufs}:TP={s6.true_peak_db}:LRA={s6.lra},"
        f"asplit=2[v_mix][v_sc];"
        f"{bg_chain};"
        f"[bg_in][v_sc]sidechaincompress="
        f"threshold={s6.ducking_threshold}:ratio={s6.ducking_ratio}:"
        f"attack={s6.ducking_attack_ms}:release={s6.ducking_release_ms}[bg_ducked];"
        f"[v_mix][bg_ducked]amix=inputs=2:duration=first:dropout_transition=2:normalize=0,"
        f"alimiter=limit=0.95[out_a]"
    )

    cmd: list[str] = [
        "ffmpeg",
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-threads",
        str(compute_max_cpu_threads(cfg)),
        "-i",
        str(video_path),
        "-i",
        str(synced_vocals),
        "-i",
        str(no_vocals),
    ]
    if use_sub:
        cmd.extend(["-sub_charenc", "UTF-8", "-i", str(vi_srt)])

    cmd.extend(
        [
            "-filter_complex",
            filter_complex,
            "-map",
            "0:v:0",
            "-map",
            "[out_a]",
        ]
    )

    if use_sub:
        cmd.extend(
            [
                "-map",
                "3:s:0",
                "-c:s",
                "mov_text",
                "-metadata:s:s:0",
                "language=vie",
                "-metadata:s:s:0",
                "title=Vietnamese",
            ]
        )

    cmd.extend(
        [
            "-c:v",
            "copy",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-ar",
            str(cfg.stage1_separate.sample_rate),
            "-ac",
            str(cfg.stage1_separate.channels),
            "-metadata:s:a:0",
            "language=vie",
            "-metadata:s:a:0",
            "title=Vietnamese Dub",
            "-movflags",
            "+faststart",
            str(output_mp4),
        ]
    )

    console.print(
        f"[cyan]Stage 6:[/cyan] Hòa âm (`loudnorm` {s6.target_lufs} LUFS + `sidechaincompress` Auto-Ducking) "
        f"& mux `-c:v copy`{' + soft-sub vi.srt' if use_sub else ''}..."
    )
    _run_ffmpeg(cmd, "Stage 6 Mix & Mux")

    size_mb = output_mp4.stat().st_size / (1024 * 1024)
    console.print(
        f"[bold green]Stage 6 hoàn thành![/bold green] ({size_mb:.2f} MB)\n"
        f"  - video_vidub.mp4: {output_mp4}"
    )
    return output_mp4
