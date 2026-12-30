"""Stage 2: Speech-to-Text, Forced Alignment & Smart Segmentation (TinyASR / WhisperX)."""

from __future__ import annotations

import gc
import json
import os
import re
import threading
from pathlib import Path
from typing import Any

from rich.console import Console

from src.config import AppConfig
from src.stage2_tinyasr import transcribe_words_with_tinyasr

console = Console()

SENTENCE_END_RE = re.compile(r"[.!?][\"'\)\]]*$")
CLAUSE_END_RE = re.compile(r"[,;:][\"'\)\]]*$")


def _format_srt_timestamp(seconds: float) -> str:
    """Format float seconds into SRT timestamp `HH:MM:SS,mmm`."""
    total_ms = max(0, int(round(seconds * 1000)))
    hours, rem = divmod(total_ms, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    secs, ms = divmod(rem, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{ms:03d}"


def _write_srt(segments: list[dict[str, Any]], srt_path: Path) -> None:
    """Write segments list to a UTF-8 SRT subtitle file."""
    lines: list[str] = []
    for seg in segments:
        start_ts = _format_srt_timestamp(float(seg["start"]))
        end_ts = _format_srt_timestamp(float(seg["end"]))
        lines.append(str(seg["id"]))
        lines.append(f"{start_ts} --> {end_ts}")
        lines.append(str(seg["en"]).strip())
        lines.append("")
    srt_path.write_text("\n".join(lines), encoding="utf-8")


def _extract_aligned_words(aligned_result: dict[str, Any]) -> list[dict[str, Any]]:
    """Flatten word-level timestamps from WhisperX alignment output, interpolating missing timestamps."""
    flat_words: list[dict[str, Any]] = []
    for seg in aligned_result.get("segments", []):
        seg_start = float(seg.get("start", 0.0))
        seg_end = float(seg.get("end", seg_start))
        words = seg.get("words") or []

        if not words:
            text = str(seg.get("text", "")).strip()
            if text:
                flat_words.append({"word": text, "start": seg_start, "end": seg_end})
            continue

        # Collect words and interpolate missing start/end within the segment
        seg_words: list[dict[str, Any]] = []
        for w in words:
            token = str(w.get("word", "")).strip()
            if not token:
                continue
            seg_words.append(
                {
                    "word": token,
                    "start": float(w["start"]) if "start" in w and w["start"] is not None else None,
                    "end": float(w["end"]) if "end" in w and w["end"] is not None else None,
                }
            )

        n = len(seg_words)
        for idx, item in enumerate(seg_words):
            if item["start"] is None:
                prev_end = seg_words[idx - 1]["end"] if idx > 0 and seg_words[idx - 1]["end"] is not None else seg_start
                item["start"] = prev_end
            if item["end"] is None:
                # Look ahead for next known start
                next_start = seg_end
                for j in range(idx + 1, n):
                    if seg_words[j]["start"] is not None:
                        next_start = seg_words[j]["start"]
                        break
                item["end"] = max(item["start"], next_start)

        flat_words.extend(seg_words)

    return flat_words


def smart_segment_words(
    words: list[dict[str, Any]],
    *,
    min_sec: float = 1.5,
    max_sec: float = 7.0,
    pause_split_sec: float = 0.4,
) -> list[dict[str, Any]]:
    """Group aligned words into natural subtitle blocks (1.5s–7.0s) prioritizing punctuation & pauses."""
    if not words:
        return []

    raw_blocks: list[list[dict[str, Any]]] = []
    buf: list[dict[str, Any]] = []

    def flush(block: list[dict[str, Any]]) -> None:
        if block:
            raw_blocks.append(block)

    for idx, word in enumerate(words):
        buf.append(word)
        seg_start = float(buf[0]["start"])
        seg_end = float(buf[-1]["end"])
        dur = max(0.0, seg_end - seg_start)

        next_word = words[idx + 1] if idx + 1 < len(words) else None
        gap = max(0.0, float(next_word["start"]) - seg_end) if next_word is not None else 999.0
        token = str(word["word"])

        is_sentence_end = bool(SENTENCE_END_RE.search(token))
        is_clause_end = bool(CLAUSE_END_RE.search(token))

        # 1. Strong sentence boundary
        if is_sentence_end and (dur >= min_sec or gap > pause_split_sec):
            flush(buf)
            buf = []
            continue

        # 2. Clause boundary with noticeable pause
        if is_clause_end and gap > pause_split_sec and dur >= min_sec:
            flush(buf)
            buf = []
            continue

        # 3. Long silence gap even without punctuation
        if gap > max(pause_split_sec * 2.0, 0.8) and dur >= min_sec:
            flush(buf)
            buf = []
            continue

        # 4. Hard duration limit: try to backtrack to best punctuation/pause split
        if dur >= max_sec:
            best_split: int | None = None
            for k in range(len(buf) - 1, 0, -1):
                cand_dur = float(buf[k - 1]["end"]) - seg_start
                if cand_dur < min_sec:
                    break
                cand_tok = str(buf[k - 1]["word"])
                cand_gap = float(buf[k]["start"]) - float(buf[k - 1]["end"])
                if SENTENCE_END_RE.search(cand_tok) or CLAUSE_END_RE.search(cand_tok) or cand_gap > pause_split_sec:
                    best_split = k
                    break

            if best_split is not None:
                flush(buf[:best_split])
                buf = buf[best_split:]
            else:
                flush(buf)
                buf = []

    if buf:
        flush(buf)

    # Post-pass: merge ultra-short trailing/isolated fragments (< 0.6s) when safe
    merged_blocks: list[list[dict[str, Any]]] = []
    for block in raw_blocks:
        b_start = float(block[0]["start"])
        b_end = float(block[-1]["end"])
        b_dur = b_end - b_start
        if merged_blocks and b_dur < 0.6:
            prev = merged_blocks[-1]
            combined_dur = b_end - float(prev[0]["start"])
            gap = b_start - float(prev[-1]["end"])
            if combined_dur <= max_sec + 0.5 and gap <= 0.5:
                prev.extend(block)
                continue
        merged_blocks.append(block)

    segments: list[dict[str, Any]] = []
    for i, block in enumerate(merged_blocks, start=1):
        start = round(float(block[0]["start"]), 3)
        end = round(max(start + 0.05, float(block[-1]["end"])), 3)
        text = " ".join(str(w["word"]).strip() for w in block).strip()
        text = re.sub(r"\s+([.,!?;:])", r"\1", text)
        segments.append(
            {
                "id": i,
                "start": start,
                "end": end,
                "duration_sec": round(end - start, 3),
                "en": text,
            }
        )
    return segments


def _resolve_whisper_candidates(cfg: AppConfig) -> list[tuple[str, str]]:
    """Build ordered (device, compute_type) candidates with automatic CPU int8 fallback."""
    pref = cfg.hardware.device.strip().lower()
    cpu_ct = cfg.hardware.cpu_compute_type
    if pref == "cpu":
        return [("cpu", cpu_ct)]

    try:
        import torch  # type: ignore[import-not-found]

        if torch.cuda.is_available():
            cuda_ct = cfg.hardware.cuda_compute_type
            candidates: list[tuple[str, str]] = [("cuda", cuda_ct)]
            if cuda_ct != "int8":
                candidates.append(("cuda", "int8"))
            candidates.append(("cpu", cpu_ct))
            return candidates
    except Exception:
        pass

    return [("cpu", cpu_ct)]


def _clear_cuda() -> None:
    gc.collect()
    try:
        import torch  # type: ignore[import-not-found]

        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    except Exception:
        pass


def _run_whisperx_words(
    vocals_path: Path,
    cfg: AppConfig,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Run WhisperX transcription + forced alignment and return word timestamps + metadata."""
    # PyTorch 2.6 defaults weights_only=True which can break pyannote VAD checkpoint loading in WhisperX
    os.environ.setdefault("TORCH_FORCE_NO_WEIGHTS_ONLY_LOAD", "1")
    os.environ.setdefault("PYTORCH_CUDA_ALLOC_CONF", "max_split_size_mb:128")

    import whisperx  # type: ignore[import-not-found]

    s2 = cfg.stage2_transcribe
    audio = whisperx.load_audio(str(vocals_path))

    candidates = _resolve_whisper_candidates(cfg)
    result: dict[str, Any] | None = None
    used_device = "cpu"
    used_compute = cfg.hardware.cpu_compute_type
    last_exc: Exception | None = None

    for device, compute_type in candidates:
        console.print(
            f"[cyan]Stage 2.1:[/cyan] Chạy WhisperX ([bold]{s2.model_size}[/bold]) "
            f"trên [bold]{device}[/bold] (compute_type={compute_type})..."
        )
        try:
            model = whisperx.load_model(
                s2.model_size,
                device,
                compute_type=compute_type,
                language=s2.language or None,
                vad_options={"vad_onset": s2.vad_onset, "vad_offset": s2.vad_offset},
            )
            batch_sz = s2.batch_size if device == "cuda" else max(2, min(4, s2.batch_size))
            if device == "cuda":
                try:
                    import torch  # type: ignore[import-not-found]

                    vram_gb = torch.cuda.get_device_properties(0).total_memory / (1024**3)
                    if vram_gb <= 4.5:
                        batch_sz = min(batch_sz, 2)
                except Exception:
                    pass
            result = model.transcribe(
                audio,
                batch_size=batch_sz,
                language=s2.language or None,
                print_progress=True,
            )
            used_device = device
            used_compute = compute_type
            del model
            _clear_cuda()
            last_exc = None
            break
        except Exception as exc:
            last_exc = exc
            console.print(
                f"[yellow]WhisperX lỗi trên {device} ({compute_type}): {exc}. "
                f"Đang thử fallback...[/yellow]"
            )
            _clear_cuda()
            continue

    if result is None:
        raise RuntimeError(f"WhisperX thất bại trên mọi thiết bị: {last_exc}")

    detected_lang = str(result.get("language") or s2.language or "en")

    # Stage 2.2: Forced Alignment (CUDA with CPU fallback)
    align_devices = [used_device] if used_device == "cpu" else ["cuda", "cpu"]
    aligned_result: dict[str, Any] | None = None
    for align_dev in align_devices:
        console.print(
            f"[cyan]Stage 2.2:[/cyan] Chạy Forced Alignment (ngôn ngữ: [bold]{detected_lang}[/bold]) "
            f"trên [bold]{align_dev}[/bold]..."
        )
        try:
            align_model, metadata = whisperx.load_align_model(
                language_code=detected_lang,
                device=align_dev,
            )
            aligned_result = whisperx.align(
                result["segments"],
                align_model,
                metadata,
                audio,
                align_dev,
                return_char_alignments=False,
            )
            del align_model
            _clear_cuda()
            break
        except Exception as exc:
            console.print(
                f"[yellow]Forced Alignment lỗi trên {align_dev}: {exc}. Đang thử fallback...[/yellow]"
            )
            _clear_cuda()
            continue

    if aligned_result is None:
        console.print("[yellow]Không thể chạy Forced Alignment, dùng timestamp cấp đoạn từ WhisperX.[/yellow]")
        aligned_result = result

    words = _extract_aligned_words(aligned_result)
    meta = {
        "engine": "whisperx",
        "language": detected_lang,
        "model_size": s2.model_size,
        "device_used": f"{used_device} ({used_compute})",
    }
    return words, meta


def run_stage2(
    vocals_path: Path,
    workspace_dir: Path,
    cfg: AppConfig,
    *,
    asr_engine: str | None = None,
    force: bool = False,
    cancel_event: threading.Event | None = None,
) -> dict[str, Path]:
    """Transcribe vocals (TinyASR or WhisperX), align word timestamps, and export source.json & source.srt."""
    if not vocals_path.exists():
        raise FileNotFoundError(
            f"Không tìm thấy file vocals tại {vocals_path}. Hãy chạy Stage 1 (`separate`) trước."
        )

    workspace_dir.mkdir(parents=True, exist_ok=True)
    source_json_path = workspace_dir / "source.json"
    source_srt_path = workspace_dir / "source.srt"

    if not force and source_json_path.exists() and source_srt_path.exists():
        console.print(
            f"[green]Stage 2 đã hoàn thành trước đó (checkpoint tồn tại). Dùng --force để chạy lại.[/green]\n"
            f"  - source.json: {source_json_path}\n"
            f"  - source.srt:  {source_srt_path}"
        )
        return {"source_json": source_json_path, "source_srt": source_srt_path}

    s2 = cfg.stage2_transcribe
    engine = (asr_engine or s2.asr_engine or "tinyasr").strip().lower()
    if engine not in {"tinyasr", "whisperx", "auto"}:
        raise ValueError(f"ASR engine không hợp lệ: '{engine}'. Chỉ hỗ trợ: tinyasr | whisperx.")

    # Optional context hint from video filename (stage1_meta.json) for TinyASR OOV biasing
    context_hint: str | None = None
    meta_s1_path = workspace_dir / "stage1_meta.json"
    if meta_s1_path.exists():
        try:
            vp = json.loads(meta_s1_path.read_text(encoding="utf-8")).get("video_path", "")
            if vp:
                context_hint = Path(vp).stem
        except Exception:
            pass

    if engine in {"tinyasr", "auto"}:
        try:
            words, meta = transcribe_words_with_tinyasr(
                vocals_path,
                cfg,
                language=s2.language,
                context=context_hint,
                cancel_event=cancel_event,
            )
        except InterruptedError:
            raise
        except Exception as exc:
            if engine == "auto":
                console.print(
                    f"[yellow]TinyASR lỗi ({exc}), tự động fallback sang WhisperX...[/yellow]"
                )
                words, meta = _run_whisperx_words(vocals_path, cfg)
            else:
                raise
    else:
        words, meta = _run_whisperx_words(vocals_path, cfg)

    # Stage 2.3: Smart Segmentation
    console.print("[cyan]Stage 2.3:[/cyan] Chạy Smart Segmentation xuất source.json & source.srt...")
    segments = smart_segment_words(
        words,
        min_sec=s2.min_segment_sec,
        max_sec=s2.max_segment_sec,
        pause_split_sec=s2.pause_split_sec,
    )

    payload = {
        "engine": meta["engine"],
        "language": meta["language"],
        "model_size": meta["model_size"],
        "device_used": meta["device_used"],
        "segment_count": len(segments),
        "segments": segments,
    }
    source_json_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    _write_srt(segments, source_srt_path)

    console.print(
        f"[bold green]Stage 2 hoàn thành![/bold green] Engine=[bold]{meta['engine']}[/bold], "
        f"tổng cộng [bold]{len(segments)}[/bold] segments.\n"
        f"  - source.json: {source_json_path}\n"
        f"  - source.srt:  {source_srt_path}"
    )
    return {"source_json": source_json_path, "source_srt": source_srt_path}
