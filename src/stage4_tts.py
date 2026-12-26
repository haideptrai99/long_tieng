"""Stage 4: Local Vietnamese Neural TTS (ZeroTTS) & Silence Trimming (pydub)."""

from __future__ import annotations

import hashlib
import json
import os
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


def run_stage4(
    workspace_dir: Path,
    cfg: AppConfig,
    *,
    voice: str | None = None,
    force: bool = False,
) -> Path:
    """Synthesize Vietnamese audio segments locally with ZeroTTS and trim leading/trailing silence."""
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
    pending_ids: set[int] = set()
    for seg in segments:
        seg_id = int(seg["id"])
        cur_hash = _text_hash(model_id, chosen_voice, s4.cfg_scale, s4.audio_temperature, str(seg["tts_text"]))
        wav_path = tts_dir / f"seg_{seg_id:04d}.wav"
        prev = prev_manifest.get(str(seg_id))
        if force or not wav_path.exists() or not prev or prev.get("hash") != cur_hash:
            pending_ids.add(seg_id)

    updated_manifest: dict[str, dict[str, Any]] = dict(prev_manifest) if not force else {}
    if not pending_ids:
        console.print(
            f"[green]Stage 4 đã hoàn thành trước đó (cache ZeroTTS khớp {len(segments)}/{len(segments)} câu). "
            f"Dùng --force để tạo lại.[/green]\n"
            f"  - Thư mục audio: {tts_dir}"
        )
        return tts_dir

    os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
    from zerotts import ZeroTTS, normalize_vi_text  # type: ignore[import-not-found]

    max_threads = compute_max_cpu_threads(cfg)
    console.print(
        f"[cyan]Stage 4:[/cyan] Nạp mô hình cục bộ [bold]{model_id}[/bold] "
        f"(giọng: [bold]{chosen_voice}[/bold], CPU limit: {max_threads}/{os.cpu_count() or 4} luồng, "
        f"cần tạo {len(pending_ids)}/{len(segments)} segments)..."
    )
    tts = ZeroTTS.from_pretrained(
        model_id,
        intra_op_num_threads=max_threads,
        codec_intra_op_num_threads=max_threads,
    )
    available_voices = tts.list_voices()
    if chosen_voice not in available_voices:
        raise ValueError(
            f"Giọng '{chosen_voice}' không có trong ZeroTTS. "
            f"Các giọng hỗ trợ: {', '.join(available_voices)}"
        )

    native_sr = int(getattr(tts, "sample_rate", 48000))
    target_sr = cfg.stage1_separate.sample_rate
    target_ch = cfg.stage1_separate.channels

    def _flush_manifest() -> None:
        manifest_path.write_text(
            json.dumps(
                {
                    "engine": "zerotts",
                    "model_id": model_id,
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
    skipped = 0

    with Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        BarColumn(),
        TextColumn("{task.completed}/{task.total}"),
        TimeElapsedColumn(),
        console=console,
    ) as progress:
        task_id = progress.add_task(f"ZeroTTS ({chosen_voice})", total=len(segments))

        try:
            for seg in segments:
                seg_id = int(seg["id"])
                tts_text = str(seg["tts_text"]).strip()
                cur_hash = _text_hash(model_id, chosen_voice, s4.cfg_scale, s4.audio_temperature, tts_text)
                wav_path = tts_dir / f"seg_{seg_id:04d}.wav"

                if seg_id not in pending_ids:
                    skipped += 1
                    progress.advance(task_id)
                    continue

                raw_tmp = tts_dir / f"seg_{seg_id:04d}.raw.wav"
                spoken_text = normalize_vi_text(tts_text)
                try:
                    audio_arr = tts.synthesize(
                        spoken_text,
                        voice=chosen_voice,
                        cfg_scale=s4.cfg_scale,
                        audio_temperature=s4.audio_temperature,
                    )
                    audio_np = np.squeeze(np.asarray(audio_arr, dtype=np.float32))
                    if audio_np.size == 0:
                        raise RuntimeError(f"ZeroTTS trả về âm thanh rỗng cho segment ID {seg_id}.")
                    if audio_np.ndim > 1 and audio_np.shape[0] <= 2 and audio_np.shape[1] > 2:
                        audio_np = audio_np.T

                    sf.write(str(raw_tmp), audio_np, native_sr, format="WAV", subtype="PCM_16")
                    raw_seg = AudioSegment.from_wav(str(raw_tmp))
                    trimmed = _trim_silence(
                        raw_seg,
                        silence_thresh_db=s4.silence_thresh_db,
                        keep_silence_ms=s4.keep_silence_ms,
                    )
                    normalized = (
                        trimmed.set_frame_rate(target_sr)
                        .set_channels(target_ch)
                        .set_sample_width(2)
                    )
                    normalized.export(str(wav_path), format="wav")
                    duration_sec = round(len(normalized) / 1000.0, 3)
                finally:
                    if raw_tmp.exists():
                        raw_tmp.unlink(missing_ok=True)

                updated_manifest[str(seg_id)] = {
                    "id": seg_id,
                    "file": wav_path.name,
                    "engine": "zerotts",
                    "voice": chosen_voice,
                    "hash": cur_hash,
                    "normalized_text": spoken_text,
                    "actual_audio_sec": duration_sec,
                }
                synthesized += 1
                _flush_manifest()
                progress.advance(task_id)
        finally:
            _flush_manifest()

    console.print(
        f"[bold green]Stage 4 (ZeroTTS) hoàn thành![/bold green] "
        f"Tạo mới: [bold]{synthesized}[/bold] | Bỏ qua (cache khớp): [bold]{skipped}[/bold]\n"
        f"  - Thư mục audio: {tts_dir}"
    )
    return tts_dir
