"""Stage 2 TinyASR backend: model auto-download/gunzip + native Rust CLI runner."""

from __future__ import annotations

import gzip
import json
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from rich.console import Console

from src.config import PROJECT_ROOT, AppConfig, compute_max_cpu_threads

console = Console()

# Mapping from ISO language code -> TinyASR model archive filename
LANG_TO_MODEL_GZ: dict[str, str] = {
    "en": "en-ru-uk.tzf.gz",
    "ru": "en-ru-uk.tzf.gz",
    "uk": "en-ru-uk.tzf.gz",
    "es": "en-es-it-pt.tzf.gz",
    "it": "en-es-it-pt.tzf.gz",
    "pt": "en-es-it-pt.tzf.gz",
    "fr": "fr-de.tzf.gz",
    "de": "fr-de.tzf.gz",
    "zh": "zh.tzf.gz",
    "yue": "yue.tzf.gz",
    "ja": "ja.tzf.gz",
    "ko": "ko.tzf.gz",
    "vi": "vi.tzf.gz",
    "ar": "ar.tzf.gz",
    "hi": "hi-mr-ur.tzf.gz",
    "mr": "hi-mr-ur.tzf.gz",
    "ur": "hi-mr-ur.tzf.gz",
    "id": "id-ms.tzf.gz",
    "ms": "id-ms.tzf.gz",
    "nl": "nl-sv-no-da-is-af.tzf.gz",
    "sv": "nl-sv-no-da-is-af.tzf.gz",
    "no": "nl-sv-no-da-is-af.tzf.gz",
    "da": "nl-sv-no-da-is-af.tzf.gz",
    "is": "nl-sv-no-da-is-af.tzf.gz",
    "af": "nl-sv-no-da-is-af.tzf.gz",
    "pl": "pl-cs-sk.tzf.gz",
    "cs": "pl-cs-sk.tzf.gz",
    "sk": "pl-cs-sk.tzf.gz",
    "tr": "tr-az.tzf.gz",
    "az": "tr-az.tzf.gz",
    "th": "th-lo.tzf.gz",
    "lo": "th-lo.tzf.gz",
    "bg": "bg-sr-hr-bs-sl-mk.tzf.gz",
    "sr": "bg-sr-hr-bs-sl-mk.tzf.gz",
    "hr": "bg-sr-hr-bs-sl-mk.tzf.gz",
    "bs": "bg-sr-hr-bs-sl-mk.tzf.gz",
    "sl": "bg-sr-hr-bs-sl-mk.tzf.gz",
    "mk": "bg-sr-hr-bs-sl-mk.tzf.gz",
    "hu": "hu-fi-et.tzf.gz",
    "fi": "hu-fi-et.tzf.gz",
    "et": "hu-fi-et.tzf.gz",
    "ro": "ro-sq.tzf.gz",
    "sq": "ro-sq.tzf.gz",
    "he": "he.tzf.gz",
    "el": "el.tzf.gz",
    "fa": "fa.tzf.gz",
    "bn": "bn.tzf.gz",
}

VAD_GZ_NAME = "silero_vad.onnx.gz"

DOWNLOAD_MIRRORS = (
    "https://huggingface.co/TelegramMessenger/TinyASR/resolve/main/{filename}",
    "https://raw.githubusercontent.com/dkaraush/tinyasr/main/models/{filename}",
)


def get_tinyasr_cli_path() -> Path:
    """Return the expected path to the compiled native `tinyasr_cli` executable."""
    exe_name = "tinyasr_cli.exe" if sys.platform == "win32" else "tinyasr_cli"
    return PROJECT_ROOT / "tools" / "tinyasr_cli" / "target" / "release" / exe_name


def check_tinyasr_cli() -> tuple[bool, str]:
    """Check whether `tinyasr_cli` has been built and responds to `--version`."""
    cli_path = get_tinyasr_cli_path()
    if not cli_path.exists():
        return (
            False,
            f"Chưa build {cli_path} (chạy: cargo build --release --manifest-path tools/tinyasr_cli/Cargo.toml)",
        )
    try:
        proc = subprocess.run(
            [str(cli_path), "--version"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            timeout=10,
        )
        detail = (proc.stdout or proc.stderr or "").strip().splitlines()
        if proc.returncode == 0 and detail:
            return True, f"{detail[0]} ({cli_path.name})"
        return False, f"Lỗi chạy {cli_path.name} (code={proc.returncode})"
    except Exception as exc:
        return False, f"Không thể thực thi {cli_path.name}: {exc}"


def resolve_model_gz_name(lang: str) -> str:
    """Resolve TinyASR `.tzf.gz` archive name from an ISO language code."""
    norm = (lang or "en").strip().lower().replace("_", "-")
    if norm in LANG_TO_MODEL_GZ:
        return LANG_TO_MODEL_GZ[norm]
    base = norm.split("-")[0]
    if base in LANG_TO_MODEL_GZ:
        return LANG_TO_MODEL_GZ[base]
    return f"{base}.tzf.gz"


def _gunzip_file(src_gz: Path, dst_path: Path) -> None:
    """Decompress a `.gz` archive atomically to `dst_path`."""
    dst_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = dst_path.with_suffix(dst_path.suffix + ".tmp")
    try:
        with gzip.open(src_gz, "rb") as f_in, tmp_path.open("wb") as f_out:
            shutil.copyfileobj(f_in, f_out, length=1024 * 1024)
        tmp_path.replace(dst_path)
    finally:
        tmp_path.unlink(missing_ok=True)


def _download_file(url: str, dst_path: Path) -> None:
    req = urllib.request.Request(url, headers={"User-Agent": "Auto-ViDub/1.0"})
    with urllib.request.urlopen(req, timeout=120) as resp, dst_path.open("wb") as f_out:
        shutil.copyfileobj(resp, f_out, length=1024 * 1024)


def _ensure_uncompressed_asset(gz_name: str, models_dir: Path) -> Path:
    """Ensure `<gz_name>` is extracted into `models_dir`, reusing vendor/tinyasr/models or downloading on demand."""
    assert gz_name.endswith(".gz"), f"Expected .gz filename, got: {gz_name}"
    target = models_dir / gz_name[:-3]
    if target.exists() and target.stat().st_size > 0:
        return target

    models_dir.mkdir(parents=True, exist_ok=True)

    # Fast path: reuse compressed model shipped in cloned vendor/tinyasr/models/
    vendor_gz = PROJECT_ROOT / "vendor" / "tinyasr" / "models" / gz_name
    if vendor_gz.exists() and vendor_gz.stat().st_size > 0:
        console.print(f"[cyan]TinyASR:[/cyan] Giải nén model nội bộ [bold]{gz_name}[/bold] -> {target.name}...")
        _gunzip_file(vendor_gz, target)
        return target

    # Download from mirrors and decompress
    tmp_gz = models_dir / f".{gz_name}.download"
    last_err: Exception | None = None
    try:
        for tmpl in DOWNLOAD_MIRRORS:
            url = tmpl.format(filename=gz_name)
            console.print(f"[cyan]TinyASR:[/cyan] Đang tải [bold]{gz_name}[/bold] từ {url}...")
            try:
                _download_file(url, tmp_gz)
                _gunzip_file(tmp_gz, target)
                return target
            except (urllib.error.URLError, OSError, EOFError) as exc:
                last_err = exc
                console.print(f"[yellow]Tải từ {url} thất bại: {exc}. Thử mirror tiếp theo...[/yellow]")
                tmp_gz.unlink(missing_ok=True)
    finally:
        tmp_gz.unlink(missing_ok=True)

    raise RuntimeError(f"Không thể tải model TinyASR '{gz_name}': {last_err}")


def ensure_tinyasr_models(lang: str, cfg: AppConfig) -> tuple[Path, Path]:
    """Ensure both the language `.tzf` model and `silero_vad.onnx` are ready on disk."""
    models_dir = cfg.stage2_transcribe.tinyasr_models_dir
    if not models_dir.is_absolute():
        models_dir = PROJECT_ROOT / models_dir

    model_gz = resolve_model_gz_name(lang)
    model_path = _ensure_uncompressed_asset(model_gz, models_dir)
    vad_path = _ensure_uncompressed_asset(VAD_GZ_NAME, models_dir)
    return model_path, vad_path


def _convert_audio_to_pcm_f32(
    vocals_path: Path,
    pcm_path: Path,
    cfg: AppConfig,
) -> None:
    """Convert input vocals audio to 16 kHz mono float32 little-endian raw PCM via FFmpeg."""
    cmd = [
        "ffmpeg",
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-threads",
        str(compute_max_cpu_threads(cfg)),
        "-i",
        str(vocals_path),
        "-ac",
        "1",
        "-ar",
        "16000",
        "-f",
        "f32le",
        "-acodec",
        "pcm_f32le",
        str(pcm_path),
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
        err = (proc.stderr or proc.stdout or "").strip()
        raise RuntimeError(f"FFmpeg chuyển vocals sang PCM 16kHz f32 thất bại: {err}")


def transcribe_words_with_tinyasr(
    vocals_path: Path,
    cfg: AppConfig,
    *,
    language: str | None = None,
    context: str | None = None,
    cancel_event: threading.Event | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Run native `tinyasr_cli` on `vocals_path` and return normalized word timestamps + metadata."""
    cli_path = get_tinyasr_cli_path()
    if not cli_path.exists():
        raise FileNotFoundError(
            f"Không tìm thấy TinyASR CLI tại {cli_path}. "
            f"Hãy build bằng: cargo build --release --manifest-path tools/tinyasr_cli/Cargo.toml"
        )

    s2 = cfg.stage2_transcribe
    lang = (language or s2.language or "en").strip().lower()
    model_path, vad_path = ensure_tinyasr_models(lang, cfg)
    threads = compute_max_cpu_threads(cfg)
    beam = max(1, int(s2.tinyasr_beam))

    if cancel_event is not None and cancel_event.is_set():
        raise InterruptedError("Job đã bị hủy trước khi chạy TinyASR.")

    with tempfile.TemporaryDirectory(prefix="tinyasr_") as tmp_dir:
        tmp = Path(tmp_dir)
        pcm_path = tmp / "vocals_16k_f32.raw"
        out_json = tmp / "words.json"

        console.print(
            f"[cyan]Stage 2.1 (TinyASR):[/cyan] Chuyển vocals sang PCM 16kHz mono float32 "
            f"(model=[bold]{model_path.name}[/bold], lang=[bold]{lang}[/bold], threads={threads}, beam={beam})..."
        )
        _convert_audio_to_pcm_f32(vocals_path, pcm_path, cfg)

        if cancel_event is not None and cancel_event.is_set():
            raise InterruptedError("Job đã bị hủy khi chuẩn bị audio cho TinyASR.")

        cmd = [
            str(cli_path),
            "--model",
            str(model_path),
            "--vad",
            str(vad_path),
            "--lang",
            lang,
            "--threads",
            str(threads),
            "--beam",
            str(beam),
            "--pcm",
            str(pcm_path),
            "--out",
            str(out_json),
        ]
        if context and context.strip():
            cmd.extend(["--context", context.strip()])

        t0 = time.perf_counter()
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
        )

        stderr_lines: list[str] = []

        def _drain_stderr() -> None:
            assert proc.stderr is not None
            for raw_line in proc.stderr:
                line = raw_line.strip()
                if line:
                    stderr_lines.append(line)
                    console.print(line, style="dim", markup=False)

        err_thread = threading.Thread(target=_drain_stderr, daemon=True)
        err_thread.start()

        while proc.poll() is None:
            if cancel_event is not None and cancel_event.is_set():
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                err_thread.join(timeout=2)
                raise InterruptedError("Job đã bị hủy khi đang chạy TinyASR.")
            time.sleep(0.2)

        err_thread.join(timeout=5)
        stdout_text = (proc.stdout.read() if proc.stdout else "").strip()
        elapsed = time.perf_counter() - t0

        if proc.returncode != 0:
            err_tail = "\n".join(stderr_lines[-10:]) or stdout_text
            raise RuntimeError(f"TinyASR CLI thoát lỗi mã {proc.returncode}:\n{err_tail}")

        if not out_json.exists():
            raise RuntimeError("TinyASR CLI kết thúc nhưng không tạo ra file words.json.")

        raw_data = json.loads(out_json.read_text(encoding="utf-8"))

    # Normalize word tokens for smart_segment_words()
    words: list[dict[str, Any]] = []
    for item in raw_data.get("words", []):
        token = str(item.get("word", "")).replace("\r", " ").replace("\n", " ").strip()
        if not token:
            continue
        start = float(item.get("start", 0.0))
        end = max(start, float(item.get("end", start)))
        if item.get("join") and words:
            words[-1]["word"] = f"{words[-1]['word']}{token}"
            words[-1]["end"] = max(float(words[-1]["end"]), end)
        else:
            words.append({"word": token, "start": start, "end": end})

    meta = {
        "engine": "tinyasr",
        "language": str(raw_data.get("language") or lang),
        "model_size": model_path.name,
        "device_used": f"cpu SIMD (threads={threads}, beam={beam})",
        "elapsed_sec": round(elapsed, 2),
        "word_count": len(words),
    }
    return words, meta
