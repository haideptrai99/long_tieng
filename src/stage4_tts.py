"""Stage 4: Local Vietnamese Neural TTS (ZeroTTS GPU/Batch + CPU Fallback) & Silence Trimming."""

from __future__ import annotations

import gc
import hashlib
import json
import os
import time
from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf
from pydub import AudioSegment
from pydub.silence import detect_leading_silence
from rich.console import Console
from rich.progress import BarColumn, Progress, SpinnerColumn, TextColumn, TimeElapsedColumn

from src.config import AppConfig, compute_max_cpu_threads

console = Console()

TTS_RAW_DIRNAME = "tts_raw"
TTS_MANIFEST_NAME = "tts_manifest.json"


def _text_hash(model_id: str, voice: str, cfg_scale: float, temp: float, tts_text: str) -> str:
    payload = f"zerotts|{model_id}|{voice}|{cfg_scale:.2f}|{temp:.2f}|{tts_text.strip()}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def _trim_silence(
    audio: AudioSegment,
    *,
    silence_thresh_db: float,
    keep_silence_ms: int,
) -> AudioSegment:
    """Trim leading and trailing silence while preserving a tiny natural padding."""
    if len(audio) == 0:
        return audio

    lead = detect_leading_silence(audio, silence_threshold=silence_thresh_db, chunk_size=10)
    trail = detect_leading_silence(audio.reverse(), silence_threshold=silence_thresh_db, chunk_size=10)

    start_ms = max(0, lead - keep_silence_ms)
    end_ms = min(len(audio), len(audio) - max(0, trail - keep_silence_ms))

    if end_ms <= start_ms:
        return audio
    return audio[start_ms:end_ms]


def _clear_cuda_cache() -> None:
    """Release unused Python & PyTorch CUDA memory before/after Stage 4."""
    gc.collect()
    try:
        import torch  # type: ignore[import-not-found]

        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    except Exception:
        pass


def _is_cuda_oom(exc: BaseException) -> bool:
    msg = str(exc).lower()
    return (
        "out of memory" in msg
        or "cuda error" in msg
        or "cublas" in msg
        or "cudnn" in msg
        or exc.__class__.__name__ == "OutOfMemoryError"
    )


def _normalize_device_name(raw_device: str | None, fallback: str) -> str:
    val = (raw_device or fallback or "auto").strip().lower()
    if val in {"auto", "cpu"} or val.startswith("cuda"):
        return val
    return "auto"


def _build_batch_ladder(requested: int, fallback_batches: list[int]) -> list[int]:
    """Build descending batch sizes starting from <= requested down to 1."""
    req = max(1, int(requested))
    ladder = [req]
    for b in sorted({max(1, int(x)) for x in fallback_batches}, reverse=True):
        if b < req and b not in ladder:
            ladder.append(b)
    if 1 not in ladder:
        ladder.append(1)
    return ladder


def _load_zerotts(model_id: str, requested_device: str, max_threads: int) -> tuple[Any, str]:
    """Load ZeroTTS with requested device, falling back cleanly to CPU on CUDA error."""
    from zerotts import ZeroTTS  # type: ignore[import-not-found]

    if requested_device != "cpu":
        try:
            tts = ZeroTTS.from_pretrained(
                model_id,
                device=requested_device,
                intra_op_num_threads=max_threads,
                codec_intra_op_num_threads=max_threads,
            )
            actual = str(getattr(tts, "device", requested_device))
            return tts, actual
        except Exception as exc:
            console.print(
                f"[yellow]Cảnh báo ZeroTTS ({requested_device}): {exc}. "
                f"Tự động fallback sang CPU (ONNX)...[/yellow]"
            )
            _clear_cuda_cache()

    tts = ZeroTTS.from_pretrained(
        model_id,
        device="cpu",
        intra_op_num_threads=max_threads,
        codec_intra_op_num_threads=max_threads,
    )
    return tts, "cpu"


def _save_and_normalize_wav(
    audio_arr: Any,
    *,
    seg_id: int,
    tts_dir: Path,
    native_sr: int,
    target_sr: int,
    target_ch: int,
    silence_thresh_db: float,
    keep_silence_ms: int,
) -> tuple[Path, float]:
    """Convert raw ZeroTTS float32 array to trimmed, normalized WAV file."""
    wav_path = tts_dir / f"seg_{seg_id:04d}.wav"
    raw_tmp = tts_dir / f"seg_{seg_id:04d}.raw.wav"
    try:
        audio_np = np.squeeze(np.asarray(audio_arr, dtype=np.float32))
        if audio_np.size == 0:
            raise RuntimeError(f"ZeroTTS trả về âm thanh rỗng cho segment ID {seg_id}.")
        if audio_np.ndim > 1 and audio_np.shape[0] <= 2 and audio_np.shape[1] > 2:
            audio_np = audio_np.T

        sf.write(str(raw_tmp), audio_np, native_sr, format="WAV", subtype="PCM_16")
        raw_seg = AudioSegment.from_wav(str(raw_tmp))
        trimmed = _trim_silence(
            raw_seg,
            silence_thresh_db=silence_thresh_db,
            keep_silence_ms=keep_silence_ms,
        )
        normalized = (
            trimmed.set_frame_rate(target_sr)
            .set_channels(target_ch)
            .set_sample_width(2)
        )
        normalized.export(str(wav_path), format="wav")
        duration_sec = round(len(normalized) / 1000.0, 3)
        return wav_path, duration_sec
    finally:
        if raw_tmp.exists():
            raw_tmp.unlink(missing_ok=True)


def run_stage4(
    workspace_dir: Path,
    cfg: AppConfig,
    *,
    voice: str | None = None,
    device: str | None = None,
    batch_size: int | None = None,
    force: bool = False,
) -> Path:
    """Synthesize Vietnamese audio segments locally with ZeroTTS (GPU batch or CPU ONNX) and trim silence."""
    translated_json = workspace_dir / "translated_vi.json"
    if not translated_json.exists():
        raise FileNotFoundError(
            f"Không tìm thấy {translated_json}. Hãy hoàn thành Stage 3 (`merge-translate`) trước."
        )

    data = json.loads(translated_json.read_text(encoding="utf-8"))
    segments: list[dict[str, Any]] = data.get("segments", [])
    if not segments:
        raise ValueError(f"{translated_json} không có segment nào.")

    s4 = cfg.stage4_tts
    chosen_voice = voice or s4.voice
    model_id = s4.model_id
    requested_device = _normalize_device_name(device, s4.device)
    requested_batch = max(1, int(batch_size if batch_size is not None else s4.batch_size))

    tts_dir = workspace_dir / TTS_RAW_DIRNAME
    tts_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = tts_dir / TTS_MANIFEST_NAME

    prev_manifest: dict[str, dict[str, Any]] = {}
    if manifest_path.exists() and not force:
        try:
            prev_manifest = json.loads(manifest_path.read_text(encoding="utf-8")).get("segments", {})
        except Exception:
            prev_manifest = {}

    # Check which segments actually need synthesis before loading the model
    pending_segments: list[dict[str, Any]] = []
    pending_ids: set[int] = set()
    for seg in segments:
        seg_id = int(seg["id"])
        cur_hash = _text_hash(model_id, chosen_voice, s4.cfg_scale, s4.audio_temperature, str(seg["tts_text"]))
        wav_path = tts_dir / f"seg_{seg_id:04d}.wav"
        prev = prev_manifest.get(str(seg_id))
        if force or not wav_path.exists() or not prev or prev.get("hash") != cur_hash:
            pending_ids.add(seg_id)
            pending_segments.append(seg)

    updated_manifest: dict[str, dict[str, Any]] = dict(prev_manifest) if not force else {}
    if not pending_ids:
        console.print(
            f"[green]Stage 4 đã hoàn thành trước đó (cache ZeroTTS khớp {len(segments)}/{len(segments)} câu). "
            f"Dùng --force để tạo lại.[/green]\n"
            f"  - Thư mục audio: {tts_dir}"
        )
        return tts_dir

    os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
    from zerotts import normalize_vi_text  # type: ignore[import-not-found]

    max_threads = compute_max_cpu_threads(cfg)
    _clear_cuda_cache()

    t_start = time.perf_counter()
    console.print(
        f"[cyan]Stage 4:[/cyan] Nạp mô hình cục bộ [bold]{model_id}[/bold] "
        f"(giọng: [bold]{chosen_voice}[/bold], device yêu cầu: [bold]{requested_device}[/bold], "
        f"batch_size: [bold]{requested_batch}[/bold], cần tạo {len(pending_ids)}/{len(segments)} segments)..."
    )

    tts, actual_device = _load_zerotts(model_id, requested_device, max_threads)
    available_voices = tts.list_voices()
    if chosen_voice not in available_voices:
        raise ValueError(
            f"Giọng '{chosen_voice}' không có trong ZeroTTS. "
            f"Các giọng hỗ trợ: {', '.join(available_voices)}"
        )

    is_cuda = actual_device.startswith("cuda")
    can_batch = (
        is_cuda
        and s4.cfg_scale <= 1.0
        and requested_batch > 1
        and len(pending_segments) > 1
        and hasattr(tts, "synthesize_batch")
    )
    batch_ladder = _build_batch_ladder(requested_batch, s4.gpu_fallback_batches) if can_batch else [1]
    active_batch = batch_ladder[0] if can_batch else 1

    device_desc = (
        f"GPU PyTorch ({actual_device}, batch={active_batch})"
        if is_cuda
        else f"CPU ONNX ({max_threads}/{os.cpu_count() or 4} luồng)"
    )
    console.print(f"[cyan]Stage 4 Runtime:[/cyan] Đang chạy trên [bold]{device_desc}[/bold]")

    native_sr = int(getattr(tts, "sample_rate", 48000))
    target_sr = cfg.stage1_separate.sample_rate
    target_ch = cfg.stage1_separate.channels

    def _flush_manifest() -> None:
        manifest_path.write_text(
            json.dumps(
                {
                    "engine": "zerotts",
                    "model_id": model_id,
                    "device": actual_device,
                    "batch_size": active_batch if actual_device.startswith("cuda") else 1,
                    "voice": chosen_voice,
                    "segment_count": len(segments),
                    "segments": updated_manifest,
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )

    synthesized = 0
    skipped = len(segments) - len(pending_segments)

    def _record_segment(seg_id: int, spoken_text: str, cur_hash: str, audio_arr: Any) -> None:
        nonlocal synthesized
        wav_path, duration_sec = _save_and_normalize_wav(
            audio_arr,
            seg_id=seg_id,
            tts_dir=tts_dir,
            native_sr=native_sr,
            target_sr=target_sr,
            target_ch=target_ch,
            silence_thresh_db=s4.silence_thresh_db,
            keep_silence_ms=s4.keep_silence_ms,
        )
        updated_manifest[str(seg_id)] = {
            "id": seg_id,
            "file": wav_path.name,
            "engine": "zerotts",
            "device": actual_device,
            "voice": chosen_voice,
            "hash": cur_hash,
            "normalized_text": spoken_text,
            "actual_audio_sec": duration_sec,
        }
        synthesized += 1

    def _fallback_to_cpu(reason: BaseException) -> None:
        nonlocal tts, actual_device, is_cuda, can_batch, active_batch
        console.print(
            f"[yellow]ZeroTTS GPU gặp lỗi ({reason}). "
            f"Giải phóng VRAM và tự động chuyển sang CPU (ONNX) cho các câu còn lại...[/yellow]"
        )
        try:
            del tts
        except Exception:
            pass
        _clear_cuda_cache()
        tts, actual_device = _load_zerotts(model_id, "cpu", max_threads)
        is_cuda = False
        can_batch = False
        active_batch = 1

    with Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        BarColumn(),
        TextColumn("{task.completed}/{task.total}"),
        TimeElapsedColumn(),
        console=console,
    ) as progress:
        task_id = progress.add_task(f"ZeroTTS ({chosen_voice} · {actual_device})", total=len(segments))
        if skipped > 0:
            progress.advance(task_id, skipped)

        try:
            idx = 0
            ladder_pos = 0
            while idx < len(pending_segments):
                if can_batch and is_cuda and active_batch > 1:
                    # Process a macro-chunk so progress & manifest flush regularly
                    chunk_len = max(active_batch * 2, 16)
                    chunk = pending_segments[idx : idx + chunk_len]
                    spoken_list = [normalize_vi_text(str(seg["tts_text"]).strip()) for seg in chunk]
                    hash_list = [
                        _text_hash(model_id, chosen_voice, s4.cfg_scale, s4.audio_temperature, str(seg["tts_text"]).strip())
                        for seg in chunk
                    ]
                    try:
                        audios = tts.synthesize_batch(
                            spoken_list,
                            voice=chosen_voice,
                            batch_size=active_batch,
                            audio_temperature=s4.audio_temperature,
                        )
                        for seg, spoken_text, cur_hash, audio_arr in zip(chunk, spoken_list, hash_list, audios):
                            _record_segment(int(seg["id"]), spoken_text, cur_hash, audio_arr)
                            progress.advance(task_id)
                        _flush_manifest()
                        idx += len(chunk)
                        continue
                    except Exception as exc:
                        if _is_cuda_oom(exc):
                            # Drop cached batch engines and step down batch size
                            if hasattr(tts, "_batch_engines"):
                                getattr(tts, "_batch_engines").clear()
                            _clear_cuda_cache()
                            if ladder_pos + 1 < len(batch_ladder):
                                ladder_pos += 1
                                active_batch = batch_ladder[ladder_pos]
                                console.print(
                                    f"[yellow]CUDA OOM với batch_size cũ — hạ xuống batch_size={active_batch} và thử lại...[/yellow]"
                                )
                                if active_batch == 1:
                                    can_batch = False
                                continue
                            _fallback_to_cpu(exc)
                            progress.update(task_id, description=f"ZeroTTS ({chosen_voice} · cpu)")
                            continue
                        raise

                # Single-utterance path (GPU batch=1, cfg_scale > 1.0, or CPU ONNX)
                seg = pending_segments[idx]
                seg_id = int(seg["id"])
                tts_text = str(seg["tts_text"]).strip()
                cur_hash = _text_hash(model_id, chosen_voice, s4.cfg_scale, s4.audio_temperature, tts_text)
                spoken_text = normalize_vi_text(tts_text)
                try:
                    audio_arr = tts.synthesize(
                        spoken_text,
                        voice=chosen_voice,
                        cfg_scale=s4.cfg_scale,
                        audio_temperature=s4.audio_temperature,
                    )
                except Exception as exc:
                    if is_cuda and _is_cuda_oom(exc):
                        _fallback_to_cpu(exc)
                        progress.update(task_id, description=f"ZeroTTS ({chosen_voice} · cpu)")
                        continue
                    raise

                _record_segment(seg_id, spoken_text, cur_hash, audio_arr)
                _flush_manifest()
                progress.advance(task_id)
                idx += 1
        finally:
            _flush_manifest()
            try:
                del tts
            except Exception:
                pass
            _clear_cuda_cache()

    elapsed = time.perf_counter() - t_start
    console.print(
        f"[bold green]Stage 4 (ZeroTTS · {actual_device}, batch={active_batch if actual_device.startswith('cuda') else 1}) hoàn thành trong {elapsed:.1f}s![/bold green] "
        f"Tạo mới: [bold]{synthesized}[/bold] | Bỏ qua (cache khớp): [bold]{skipped}[/bold]\n"
        f"  - Thư mục audio: {tts_dir}"
    )
    return tts_dir
