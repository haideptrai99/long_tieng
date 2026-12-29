"""Stage 3: Translation Batching, Pydantic Validation, Merging & Overflow Handling."""

from __future__ import annotations

import json
import math
import re
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field, ValidationError, field_validator
from rich.console import Console
from rich.table import Table

from src.config import AppConfig

console = Console()

BATCHES_DIRNAME = "batches"
WORD_CLEAN_RE = re.compile(r"[^\w\u00C0-\u1EF9]+", flags=re.UNICODE)


def count_vi_syllables(text: str) -> int:
    """Count Vietnamese syllables (whitespace-separated lexical tokens, excluding standalone punctuation)."""
    tokens = [WORD_CLEAN_RE.sub("", tok) for tok in text.strip().split()]
    return sum(1 for tok in tokens if tok)


def compute_max_syllables(duration_sec: float, cfg: AppConfig) -> int:
    """PRD formula: max_syllables = max(min_syllables, floor(duration_sec * syllables_per_sec))."""
    s3 = cfg.stage3_translate
    return max(s3.min_syllables, math.floor(duration_sec * s3.syllables_per_sec))


def compute_min_target_syllables(max_syllables: int, cfg: AppConfig) -> int:
    """Minimum target syllables (default 80% of max_syllables) to prevent over-shortening."""
    s3 = cfg.stage3_translate
    return max(s3.min_syllables, min(max_syllables, math.floor(max_syllables * s3.min_fill_ratio)))


def _format_srt_timestamp(seconds: float) -> str:
    total_ms = max(0, int(round(seconds * 1000)))
    hours, rem = divmod(total_ms, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    secs, ms = divmod(rem, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{ms:03d}"


def _write_vi_srt(segments: list[dict[str, Any]], srt_path: Path) -> None:
    lines: list[str] = []
    for seg in segments:
        start_ts = _format_srt_timestamp(float(seg["start"]))
        end_ts = _format_srt_timestamp(float(seg["end"]))
        lines.append(str(seg["id"]))
        lines.append(f"{start_ts} --> {end_ts}")
        lines.append(str(seg["vi_text"]).strip())
        lines.append("")
    srt_path.write_text("\n".join(lines), encoding="utf-8")


def _load_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _save_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


# ---------------------------------------------------------------------------
# Pydantic Schemas for Stage 3 Validation
# ---------------------------------------------------------------------------


class TranslatedSegmentOut(BaseModel):
    id: int = Field(..., ge=1)
    vi_text: str = Field(..., min_length=1)
    tts_text: str = Field(..., min_length=1)
    syllable_count: int = Field(..., ge=1)

    @field_validator("vi_text", "tts_text")
    @classmethod
    def _not_blank(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Nội dung không được để trống.")
        return cleaned


class TranslatedBatchOut(BaseModel):
    segments: list[TranslatedSegmentOut] = Field(..., min_length=1)


def _validate_output_payload(
    raw_data: dict[str, Any],
    expected_ids: list[int],
    forbidden_chars: str,
    max_syllables_by_id: dict[int, int] | None = None,
) -> tuple[TranslatedBatchOut | None, list[str], list[str]]:
    """Validate a translated batch or overflow output payload.

    Returns:
        (parsed_model, errors, warnings)
    """
    errors: list[str] = []
    warnings: list[str] = []

    try:
        parsed = TranslatedBatchOut.model_validate(raw_data)
    except ValidationError as exc:
        for err in exc.errors():
            loc = ".".join(str(x) for x in err.get("loc", ()))
            errors.append(f"Schema error tại `{loc}`: {err.get('msg')}")
        return None, errors, warnings

    seen_ids: set[int] = set()
    dup_ids: list[int] = []
    out_ids: list[int] = []
    for seg in parsed.segments:
        out_ids.append(seg.id)
        if seg.id in seen_ids:
            dup_ids.append(seg.id)
        seen_ids.add(seg.id)

        bad_chars = [ch for ch in forbidden_chars if ch in seg.tts_text]
        if bad_chars:
            errors.append(
                f"ID {seg.id}: `tts_text` chứa ký tự cấm {''.join(bad_chars)!r} -> {seg.tts_text!r}"
            )

        actual_syl = count_vi_syllables(seg.tts_text)
        if max_syllables_by_id and seg.id in max_syllables_by_id:
            budget = max_syllables_by_id[seg.id]
            if actual_syl > budget:
                warnings.append(
                    f"ID {seg.id}: số âm tiết thực tế ({actual_syl}) > ngân sách ({budget})"
                )

    if dup_ids:
        errors.append(f"Trùng lặp ID trong output: {dup_ids}")

    expected_set = set(expected_ids)
    missing = sorted(expected_set - seen_ids)
    extra = sorted(seen_ids - expected_set)
    if missing:
        errors.append(f"Thiếu ID so với file input: {missing}")
    if extra:
        errors.append(f"Dư ID (có thể dịch nhầm prev/next_context): {extra}")

    return (parsed if not errors else None), errors, warnings


# ---------------------------------------------------------------------------
# Stage 3 Core Operations
# ---------------------------------------------------------------------------


def prepare_translate(
    workspace_dir: Path,
    cfg: AppConfig,
    *,
    batch_size: int | None = None,
    force: bool = False,
    context_override: dict[str, Any] | None = None,
) -> list[Path]:
    """Split source.json into batch_XXX_in.json files with sliding-window context."""
    source_json = workspace_dir / "source.json"
    if not source_json.exists():
        raise FileNotFoundError(
            f"Không tìm thấy {source_json}. Hãy chạy Stage 2 (`transcribe`) trước."
        )

    source_data = _load_json(source_json)
    segments: list[dict[str, Any]] = source_data.get("segments", [])
    if not segments:
        raise ValueError(f"File {source_json} không có segment nào để dịch.")

    s3 = cfg.stage3_translate
    size = batch_size or s3.batch_size
    if size < 1:
        raise ValueError("batch_size phải >= 1.")

    batches_dir = workspace_dir / BATCHES_DIRNAME
    batches_dir.mkdir(parents=True, exist_ok=True)

    existing = sorted(batches_dir.glob("batch_*_in.json"))
    if existing and not force:
        console.print(
            f"[green]Đã có {len(existing)} file batch input tại {batches_dir}. "
            f"Dùng --force để tạo lại.[/green]"
        )
        return existing

    if force:
        for old in existing:
            old.unlink()

    prev_n = s3.prev_context_size
    next_n = s3.next_context_size
    video_context = s3.default_context.model_dump()
    if context_override:
        if context_override.get("domain"):
            video_context["domain"] = str(context_override["domain"])
        if context_override.get("tone"):
            video_context["tone"] = str(context_override["tone"])
        if isinstance(context_override.get("glossary"), dict):
            video_context["glossary"] = dict(context_override["glossary"])

    created: list[Path] = []
    total = len(segments)

    for batch_idx, start_i in enumerate(range(0, total, size), start=1):
        end_i = min(total, start_i + size)
        chunk = segments[start_i:end_i]

        prev_slice = segments[max(0, start_i - prev_n) : start_i]
        next_slice = segments[end_i : min(total, end_i + next_n)]

        batch_payload = {
            "video_context": video_context,
            "prev_context": [
                {"id": int(s["id"]), "en": str(s["en"]), "vi": ""}
                for s in prev_slice
            ],
            "segments": [
                {
                    "id": int(s["id"]),
                    "start": float(s["start"]),
                    "end": float(s["end"]),
                    "duration_sec": float(s["duration_sec"]),
                    "min_target_syllables": compute_min_target_syllables(
                        compute_max_syllables(float(s["duration_sec"]), cfg), cfg
                    ),
                    "max_syllables": compute_max_syllables(float(s["duration_sec"]), cfg),
                    "en": str(s["en"]),
                }
                for s in chunk
            ],
            "next_context": [
                {"id": int(s["id"]), "en": str(s["en"])}
                for s in next_slice
            ],
        }

        out_path = batches_dir / f"batch_{batch_idx:03d}_in.json"
        _save_json(out_path, batch_payload)
        created.append(out_path)

    console.print(
        f"[bold green]Stage 3 (prepare-translate) hoàn thành![/bold green] "
        f"Đã chia {total} segments thành [bold]{len(created)}[/bold] batch tại:\n"
        f"  {batches_dir}"
    )
    return created


def validate_translate(workspace_dir: Path, cfg: AppConfig) -> bool:
    """Validate all batch_XXX_out.json files against batch_XXX_in.json using Pydantic."""
    batches_dir = workspace_dir / BATCHES_DIRNAME
    in_files = sorted(batches_dir.glob("batch_*_in.json"))
    if not in_files:
        raise FileNotFoundError(
            f"Không tìm thấy batch_*_in.json tại {batches_dir}. Hãy chạy `prepare-translate` trước."
        )

    forbidden = cfg.stage3_translate.forbidden_tts_chars
    table = Table(title="Stage 3 Validation Report", show_header=True, header_style="bold cyan")
    table.add_column("Batch")
    table.add_column("Trạng thái")
    table.add_column("Segments")
    table.add_column("Ghi chú / Cảnh báo")

    all_ok = True
    for in_path in in_files:
        batch_name = in_path.name.replace("_in.json", "")
        out_path = in_path.with_name(f"{batch_name}_out.json")
        in_data = _load_json(in_path)
        expected_ids = [int(s["id"]) for s in in_data.get("segments", [])]
        budgets = {int(s["id"]): int(s["max_syllables"]) for s in in_data.get("segments", [])}

        if not out_path.exists():
            all_ok = False
            table.add_row(batch_name, "[red]MISSING[/red]", f"0/{len(expected_ids)}", f"Chưa có {out_path.name}")
            continue

        try:
            out_data = _load_json(out_path)
        except json.JSONDecodeError as exc:
            all_ok = False
            table.add_row(batch_name, "[red]INVALID JSON[/red]", f"-/{len(expected_ids)}", str(exc))
            continue

        parsed, errors, warnings = _validate_output_payload(
            out_data,
            expected_ids=expected_ids,
            forbidden_chars=forbidden,
            max_syllables_by_id=budgets,
        )
        if errors or parsed is None:
            all_ok = False
            table.add_row(
                batch_name,
                "[red]FAIL[/red]",
                f"{len(out_data.get('segments', []))}/{len(expected_ids)}",
                "; ".join(errors[:3]) + (f" (+{len(errors) - 3} lỗi)" if len(errors) > 3 else ""),
            )
        else:
            note = "; ".join(warnings[:2]) if warnings else "Chuẩn schema & ngân sách âm tiết"
            status = "[yellow]PASS (WARN)[/yellow]" if warnings else "[green]PASS[/green]"
            table.add_row(batch_name, status, f"{len(parsed.segments)}/{len(expected_ids)}", note)

    console.print(table)
    if not all_ok:
        raise ValueError("Validation thất bại ở ít nhất 1 batch. Hãy sửa các lỗi trên trước khi merge.")
    return True


def merge_translate(
    workspace_dir: Path,
    cfg: AppConfig,
    *,
    force: bool = False,
) -> dict[str, Path]:
    """Merge all validated batch_XXX_out.json files into translated_vi.json and vi.srt."""
    translated_json = workspace_dir / "translated_vi.json"
    vi_srt = workspace_dir / "vi.srt"

    if not force and translated_json.exists() and vi_srt.exists():
        console.print(
            f"[green]Stage 3 (merge-translate) đã có kết quả trước đó. Dùng --force để gộp lại.[/green]\n"
            f"  - translated_vi.json: {translated_json}\n"
            f"  - vi.srt:             {vi_srt}"
        )
        return {"translated_json": translated_json, "vi_srt": vi_srt}

    # Always validate before merging
    validate_translate(workspace_dir, cfg)

    source_data = _load_json(workspace_dir / "source.json")
    source_by_id = {int(s["id"]): s for s in source_data.get("segments", [])}

    batches_dir = workspace_dir / BATCHES_DIRNAME
    out_files = sorted(batches_dir.glob("batch_*_out.json"))

    merged_segments: list[dict[str, Any]] = []
    for out_path in out_files:
        parsed = TranslatedBatchOut.model_validate(_load_json(out_path))
        for seg in parsed.segments:
            src = source_by_id[seg.id]
            dur = float(src["duration_sec"])
            merged_segments.append(
                {
                    "id": seg.id,
                    "start": float(src["start"]),
                    "end": float(src["end"]),
                    "duration_sec": dur,
                    "max_syllables": compute_max_syllables(dur, cfg),
                    "en": str(src["en"]),
                    "vi_text": seg.vi_text,
                    "tts_text": seg.tts_text,
                    "syllable_count": count_vi_syllables(seg.tts_text),
                    "retry_count": 0,
                }
            )

    merged_segments.sort(key=lambda item: int(item["id"]))

    payload = {
        "source_language": source_data.get("language", "en"),
        "target_language": "vi",
        "segment_count": len(merged_segments),
        "segments": merged_segments,
    }
    _save_json(translated_json, payload)
    _write_vi_srt(merged_segments, vi_srt)

    console.print(
        f"[bold green]Stage 3 (merge-translate) hoàn thành![/bold green] "
        f"Đã gộp [bold]{len(merged_segments)}[/bold] segments.\n"
        f"  - translated_vi.json: {translated_json}\n"
        f"  - vi.srt:             {vi_srt}"
    )
    return {"translated_json": translated_json, "vi_srt": vi_srt}


def apply_overflow(workspace_dir: Path, cfg: AppConfig) -> Path:
    """Validate overflow_out.json and patch shortened segments into translated_vi.json & vi.srt."""
    translated_json = workspace_dir / "translated_vi.json"
    overflow_in = workspace_dir / "overflow_in.json"
    overflow_out = workspace_dir / "overflow_out.json"
    vi_srt = workspace_dir / "vi.srt"

    for req in (translated_json, overflow_in, overflow_out):
        if not req.exists():
            raise FileNotFoundError(f"Thiếu file bắt buộc cho apply-overflow: {req}")

    ov_in_data = _load_json(overflow_in)
    retry_items = ov_in_data.get("retry_segments", [])
    expected_ids = [int(item["id"]) for item in retry_items]
    budgets = {int(item["id"]): int(item["target_max_syllables"]) for item in retry_items}

    ov_out_data = _load_json(overflow_out)
    parsed, errors, warnings = _validate_output_payload(
        ov_out_data,
        expected_ids=expected_ids,
        forbidden_chars=cfg.stage3_translate.forbidden_tts_chars,
        max_syllables_by_id=budgets,
    )
    if errors or parsed is None:
        raise ValueError("overflow_out.json không hợp lệ:\n- " + "\n- ".join(errors))

    for w in warnings:
        console.print(f"[yellow]Cảnh báo overflow:[/yellow] {w}")

    translated_data = _load_json(translated_json)
    seg_by_id = {int(s["id"]): s for s in translated_data.get("segments", [])}

    updated_count = 0
    for seg in parsed.segments:
        if seg.id not in seg_by_id:
            raise ValueError(f"ID {seg.id} trong overflow_out.json không tồn tại trong translated_vi.json")
        target = seg_by_id[seg.id]
        target["vi_text"] = seg.vi_text
        target["tts_text"] = seg.tts_text
        target["syllable_count"] = count_vi_syllables(seg.tts_text)
        target["retry_count"] = int(target.get("retry_count", 0)) + 1
        updated_count += 1

    _save_json(translated_json, translated_data)
    _write_vi_srt(translated_data["segments"], vi_srt)

    console.print(
        f"[bold green]Stage 3 (apply-overflow) hoàn thành![/bold green] "
        f"Đã cập nhật [bold]{updated_count}[/bold] segments rút gọn vào:\n"
        f"  - translated_vi.json: {translated_json}\n"
        f"  - vi.srt:             {vi_srt}"
    )
    return translated_json
