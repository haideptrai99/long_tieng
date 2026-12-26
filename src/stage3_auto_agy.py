"""Stage 3 Automated Translation Runner powered by headless `agy.EXE` (Zero Paid API)."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Callable

from rich.console import Console

from src.config import PROJECT_ROOT, AppConfig
from src.stage3_translate import (
    BATCHES_DIRNAME,
    _load_json,
    _save_json,
    _validate_output_payload,
)

console = Console()

JSON_FENCE_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", flags=re.DOTALL | re.IGNORECASE)


def _extract_json_object(raw_text: str) -> dict[str, Any]:
    """Extract and parse a JSON object from agy stdout (supports raw JSON or fenced markdown)."""
    text = raw_text.strip()
    if not text:
        raise ValueError("agy.EXE trả về stdout rỗng.")

    # 1. Try direct JSON parse
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass

    # 2. Try fenced ```json ... ```
    match = JSON_FENCE_RE.search(text)
    if match:
        try:
            parsed = json.loads(match.group(1))
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass

    # 3. Fallback: locate outermost `{ ... }`
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end != -1 and end > start:
        parsed = json.loads(text[start : end + 1])
        if isinstance(parsed, dict):
            return parsed

    raise ValueError(f"Không tìm thấy khối JSON hợp lệ trong kết quả agy.EXE:\n{text[:400]}")


def _resolve_agy_binary(cfg: AppConfig) -> str:
    cand = cfg.stage3_translate.agy_bin or "agy.EXE"
    found = shutil.which(cand) or shutil.which("agy")
    if not found:
        raise FileNotFoundError(
            f"Không tìm thấy `{cand}` trên PATH. Hãy kiểm tra cài đặt Antigravity CLI (`agy.EXE`)."
        )
    return found


def _call_agy_json(
    prompt: str,
    cfg: AppConfig,
    *,
    cancel_event: threading.Event | None = None,
) -> dict[str, Any]:
    """Invoke `agy.EXE -p` non-interactively and parse JSON response from stdout."""
    if cancel_event and cancel_event.is_set():
        raise InterruptedError("Đã hủy theo yêu cầu người dùng.")

    agy_bin = _resolve_agy_binary(cfg)
    s3 = cfg.stage3_translate

    cmd: list[str] = [
        agy_bin,
        "-p",
        prompt,
        "--effort",
        s3.agy_effort or "low",
        "--disable-slash-commands",
        "--output-format",
        "text",
    ]
    if s3.agy_model.strip():
        cmd.extend(["--model", s3.agy_model.strip()])

    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        cwd=str(PROJECT_ROOT),
    )

    try:
        timeout = max(30, int(s3.agy_timeout_sec))
        elapsed = 0.0
        step = 0.5
        while proc.poll() is None:
            if cancel_event and cancel_event.is_set():
                proc.terminate()
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill()
                raise InterruptedError("Đã hủy tiến trình agy.EXE theo yêu cầu.")
            if elapsed >= timeout:
                proc.kill()
                raise TimeoutError(f"agy.EXE vượt quá timeout {timeout}s.")
            try:
                stdout, stderr = proc.communicate(timeout=step)
                break
            except subprocess.TimeoutExpired:
                elapsed += step
        else:
            stdout, stderr = proc.communicate(timeout=5)
    except Exception:
        if proc.poll() is None:
            proc.kill()
        raise

    if proc.returncode != 0 and not (stdout or "").strip():
        raise RuntimeError(
            f"agy.EXE lỗi mã {proc.returncode}.\nStderr:\n{(stderr or '').strip()}"
        )

    return _extract_json_object(stdout or "")


def _translate_single_batch(
    in_path: Path,
    prompt_template: str,
    cfg: AppConfig,
    *,
    force: bool = False,
    on_log: Callable[[str], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> Path:
    batch_name = in_path.name.replace("_in.json", "")
    out_path = in_path.with_name(f"{batch_name}_out.json")
    in_data = _load_json(in_path)
    expected_ids = [int(s["id"]) for s in in_data.get("segments", [])]
    budgets = {int(s["id"]): int(s["max_syllables"]) for s in in_data.get("segments", [])}
    forbidden = cfg.stage3_translate.forbidden_tts_chars

    # Skip if valid output already exists
    if not force and out_path.exists():
        try:
            existing = _load_json(out_path)
            parsed, errors, _ = _validate_output_payload(
                existing,
                expected_ids=expected_ids,
                forbidden_chars=forbidden,
                max_syllables_by_id=budgets,
            )
            if parsed is not None and not errors:
                if on_log:
                    on_log(f"[Stage 3] {batch_name}: đã có bản dịch hợp lệ (skip).")
                return out_path
        except Exception:
            pass

    max_attempts = max(1, int(cfg.stage3_translate.agy_max_retries) + 1)
    last_errors: list[str] = []

    for attempt in range(1, max_attempts + 1):
        if cancel_event and cancel_event.is_set():
            raise InterruptedError("Đã hủy Stage 3.")

        if on_log:
            on_log(f"[Stage 3] Đang dịch {batch_name} ({len(expected_ids)} câu) bằng agy.EXE (lần {attempt}/{max_attempts})...")

        error_feedback = ""
        if last_errors:
            error_feedback = (
                "\n\nLƯU Ý SỬA LỖI TỪ LẦN TRƯỚC (BẮT BUỘC KHẮC PHỤC):\n- "
                + "\n- ".join(last_errors)
            )

        full_prompt = (
            f"{prompt_template}\n\n"
            "---\n"
            "QUAN TRỌNG: KHÔNG gọi bất kỳ công cụ nào, KHÔNG ghi file. "
            "CHỈ in ra duy nhất 1 khối JSON hợp lệ theo Output Schema cho dữ liệu đầu vào dưới đây."
            f"{error_feedback}\n\n"
            "INPUT JSON:\n"
            f"```json\n{json.dumps(in_data, ensure_ascii=False, indent=2)}\n```"
        )

        try:
            raw_out = _call_agy_json(full_prompt, cfg, cancel_event=cancel_event)
            parsed, errors, warnings = _validate_output_payload(
                raw_out,
                expected_ids=expected_ids,
                forbidden_chars=forbidden,
                max_syllables_by_id=budgets,
            )
            if parsed is not None and not errors:
                _save_json(out_path, parsed.model_dump())
                warn_note = f" ({len(warnings)} cảnh báo âm tiết)" if warnings else ""
                if on_log:
                    on_log(f"[Stage 3] {batch_name}: PASS {len(parsed.segments)}/{len(expected_ids)}{warn_note}.")
                return out_path
            last_errors = errors or ["Output không khớp schema."]
        except InterruptedError:
            raise
        except Exception as exc:
            last_errors = [str(exc)]

        if on_log:
            on_log(f"[Stage 3] {batch_name} lỗi lần {attempt}: {'; '.join(last_errors[:2])}")

    raise RuntimeError(
        f"Stage 3 thất bại cho {batch_name} sau {max_attempts} lần thử: {'; '.join(last_errors)}"
    )


def translate_all_batches_with_agy(
    workspace_dir: Path,
    cfg: AppConfig,
    *,
    force: bool = False,
    on_log: Callable[[str], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> list[Path]:
    """Translate all `batches/batch_*_in.json` files in parallel using `agy.EXE`."""
    batches_dir = workspace_dir / BATCHES_DIRNAME
    in_files = sorted(batches_dir.glob("batch_*_in.json"))
    if not in_files:
        raise FileNotFoundError(f"Không tìm thấy batch_*_in.json tại {batches_dir}.")

    prompt_path = PROJECT_ROOT / cfg.project.prompts_dir / "stage3_translate.md"
    prompt_template = prompt_path.read_text(encoding="utf-8")

    workers = max(1, min(int(cfg.stage3_translate.agy_concurrency), len(in_files)))
    msg = f"[Stage 3] Bắt đầu dịch tự động {len(in_files)} batch bằng agy.EXE ({workers} luồng song song)..."
    console.print(f"[cyan]{msg}[/cyan]")
    if on_log:
        on_log(msg)

    results: list[Path] = []
    with ThreadPoolExecutor(max_workers=workers) as executor:
        futures = {
            executor.submit(
                _translate_single_batch,
                in_path,
                prompt_template,
                cfg,
                force=force,
                on_log=on_log,
                cancel_event=cancel_event,
            ): in_path
            for in_path in in_files
        }
        for fut in as_completed(futures):
            results.append(fut.result())

    results.sort()
    done_msg = f"[Stage 3] Hoàn tất dịch tự động {len(results)}/{len(in_files)} batch."
    console.print(f"[bold green]{done_msg}[/bold green]")
    if on_log:
        on_log(done_msg)
    return results


def condense_overflow_with_agy(
    workspace_dir: Path,
    cfg: AppConfig,
    *,
    on_log: Callable[[str], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> Path:
    """Run Pass 2 overflow condensing on `overflow_in.json` -> `overflow_out.json` using `agy.EXE`."""
    ov_in_path = workspace_dir / "overflow_in.json"
    ov_out_path = workspace_dir / "overflow_out.json"
    if not ov_in_path.exists():
        raise FileNotFoundError(f"Không tìm thấy {ov_in_path}.")

    ov_in_data = _load_json(ov_in_path)
    retry_items = ov_in_data.get("retry_segments", [])
    expected_ids = [int(item["id"]) for item in retry_items]
    budgets = {int(item["id"]): int(item["target_max_syllables"]) for item in retry_items}
    forbidden = cfg.stage3_translate.forbidden_tts_chars

    prompt_path = PROJECT_ROOT / cfg.project.prompts_dir / "stage3_condense.md"
    prompt_template = prompt_path.read_text(encoding="utf-8")

    max_attempts = max(1, int(cfg.stage3_translate.agy_max_retries) + 1)
    last_errors: list[str] = []

    for attempt in range(1, max_attempts + 1):
        if cancel_event and cancel_event.is_set():
            raise InterruptedError("Đã hủy Pass 2 Overflow.")

        if on_log:
            on_log(
                f"[Stage 3 - Pass 2] Đang rút gọn {len(expected_ids)} câu tràn giờ bằng agy.EXE "
                f"(lần {attempt}/{max_attempts})..."
            )

        error_feedback = ""
        if last_errors:
            error_feedback = (
                "\n\nLƯU Ý SỬA LỖI TỪ LẦN TRƯỚC:\n- " + "\n- ".join(last_errors)
            )

        full_prompt = (
            f"{prompt_template}\n\n"
            "---\n"
            "QUAN TRỌNG: KHÔNG gọi bất kỳ công cụ nào, KHÔNG ghi file. "
            "CHỈ in ra duy nhất 1 khối JSON hợp lệ theo Output Schema cho dữ liệu đầu vào dưới đây."
            f"{error_feedback}\n\n"
            "INPUT JSON:\n"
            f"```json\n{json.dumps(ov_in_data, ensure_ascii=False, indent=2)}\n```"
        )

        try:
            raw_out = _call_agy_json(full_prompt, cfg, cancel_event=cancel_event)
            parsed, errors, _ = _validate_output_payload(
                raw_out,
                expected_ids=expected_ids,
                forbidden_chars=forbidden,
                max_syllables_by_id=budgets,
            )
            if parsed is not None and not errors:
                _save_json(ov_out_path, parsed.model_dump())
                if on_log:
                    on_log(f"[Stage 3 - Pass 2] Đã rút gọn xong {len(parsed.segments)} câu -> overflow_out.json.")
                return ov_out_path
            last_errors = errors or ["Output không khớp schema."]
        except InterruptedError:
            raise
        except Exception as exc:
            last_errors = [str(exc)]

    raise RuntimeError(
        f"Pass 2 Overflow thất bại sau {max_attempts} lần thử: {'; '.join(last_errors)}"
    )
