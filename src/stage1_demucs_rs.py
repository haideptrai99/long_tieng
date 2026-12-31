"""Stage 1 Demucs-RS backend (nikhilunni/demucs-rs: Rust + Burn Vulkan GPU, persistent --mcp daemon)."""

from __future__ import annotations

import atexit
import json
import queue
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.request
import zipfile
from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf
from rich.console import Console

from src.config import PROJECT_ROOT, AppConfig

console = Console()

SUPPORTED_DEMUCS_RS_MODELS = {"htdemucs", "htdemucs_6s", "htdemucs_ft"}
DEFAULT_WINDOWS_ASSET = "demucs-x86_64-pc-windows-msvc.zip"

_MCP_SUPPORT_CACHE: dict[tuple[str, int, int], bool] = {}
_DAEMON_LOCK = threading.Lock()
_DAEMON_INSTANCE: "DemucsRsDaemon | None" = None


def resolve_demucs_rs_bin(cfg: AppConfig | None = None) -> Path:
    """Resolve the path to the native demucs-rs CLI binary."""
    rel = cfg.stage1_separate.demucs_rs_bin if cfg is not None else Path("vendor/demucs_rs/demucs.exe")
    return rel if rel.is_absolute() else (PROJECT_ROOT / rel)


def supports_mcp(bin_path: Path) -> bool:
    """Check (and cache) whether the demucs-rs binary supports persistent `--mcp` mode."""
    if not bin_path.exists():
        return False
    try:
        st = bin_path.stat()
        key = (str(bin_path.resolve()), int(st.st_size), int(st.st_mtime_ns))
    except OSError:
        return False

    if key in _MCP_SUPPORT_CACHE:
        return _MCP_SUPPORT_CACHE[key]

    try:
        proc = subprocess.run(
            [str(bin_path), "--help"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            timeout=10,
        )
        ok = proc.returncode == 0 and "--mcp" in (proc.stdout or "")
    except Exception:
        ok = False

    _MCP_SUPPORT_CACHE[key] = ok
    return ok


def check_demucs_rs_cli(cfg: AppConfig | None = None) -> tuple[bool, str]:
    """Check whether the native demucs-rs binary is present and runnable."""
    bin_path = resolve_demucs_rs_bin(cfg)
    if not bin_path.exists():
        return False, f"Chưa tải binary (sẽ tự tải on-demand về {bin_path})"
    try:
        proc = subprocess.run(
            [str(bin_path), "--help"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            timeout=10,
        )
        if proc.returncode == 0:
            first_line = next(
                (ln.strip() for ln in (proc.stdout or "").splitlines() if ln.strip()),
                "demucs-rs CLI",
            )
            mode = "daemon --mcp" if "--mcp" in (proc.stdout or "") else "one-shot CLI"
            return True, f"{first_line} [{mode}] ({bin_path})"
        return False, f"{bin_path} thoát mã {proc.returncode}"
    except Exception as exc:
        return False, f"Lỗi kiểm tra {bin_path}: {exc}"


def ensure_demucs_rs_binary(cfg: AppConfig) -> Path:
    """Ensure vendor/demucs_rs/demucs.exe exists, downloading prebuilt Windows release on demand."""
    bin_path = resolve_demucs_rs_bin(cfg)
    if bin_path.exists():
        return bin_path

    tag = cfg.stage1_separate.demucs_rs_release_tag.strip() or "v0.3.4"
    url = f"https://github.com/nikhilunni/demucs-rs/releases/download/{tag}/{DEFAULT_WINDOWS_ASSET}"
    bin_path.parent.mkdir(parents=True, exist_ok=True)

    console.print(
        f"[cyan]Demucs-RS:[/cyan] Đang tải binary Windows ({tag}) từ GitHub Release về {bin_path}..."
    )
    tmp_zip = bin_path.parent / f".{DEFAULT_WINDOWS_ASSET}.tmp"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Auto-ViDub/1.0"})
        with urllib.request.urlopen(req, timeout=120) as resp, tmp_zip.open("wb") as f_out:
            shutil.copyfileobj(resp, f_out, length=256 * 1024)

        extracted_exe: Path | None = None
        with tempfile.TemporaryDirectory(dir=str(bin_path.parent)) as extract_dir:
            with zipfile.ZipFile(tmp_zip, "r") as zf:
                zf.extractall(extract_dir)
            for cand in Path(extract_dir).rglob("demucs.exe"):
                extracted_exe = cand
                break
            if extracted_exe is None:
                raise FileNotFoundError(
                    f"Không tìm thấy demucs.exe bên trong gói release {DEFAULT_WINDOWS_ASSET}."
                )
            shutil.move(str(extracted_exe), str(bin_path))
    except Exception as exc:
        raise RuntimeError(f"Không thể tải binary demucs-rs ({url}): {exc}") from exc
    finally:
        tmp_zip.unlink(missing_ok=True)

    console.print(f"[green]Demucs-RS:[/green] Đã tải sẵn sàng tại {bin_path}")
    return bin_path


class DemucsRsDaemon:
    """Persistent JSON-RPC client for `demucs --mcp` keeping GPU shaders & weights warm in memory."""

    def __init__(self, bin_path: Path) -> None:
        self.bin_path = bin_path
        self._proc: subprocess.Popen[str] | None = None
        self._stdout_q: queue.Queue[dict[str, Any] | None] = queue.Queue()
        self._stderr_tail: list[str] = []
        self._req_id = 0
        self._call_lock = threading.Lock()

    def is_alive(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def _start_locked(self) -> None:
        if self.is_alive():
            return
        self._shutdown_locked()

        self._stdout_q = queue.Queue()
        self._stderr_tail = []
        self._req_id = 0

        proc = subprocess.Popen(
            [str(self.bin_path), "--mcp"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )
        self._proc = proc

        def _read_stdout() -> None:
            assert proc.stdout is not None
            try:
                for raw_line in proc.stdout:
                    line = raw_line.strip()
                    if not line:
                        continue
                    try:
                        self._stdout_q.put(json.loads(line))
                    except json.JSONDecodeError:
                        self._stderr_tail.append(f"[non-json stdout] {line}")
            finally:
                self._stdout_q.put(None)

        def _read_stderr() -> None:
            assert proc.stderr is not None
            for raw_line in proc.stderr:
                line = raw_line.strip()
                if not line:
                    continue
                self._stderr_tail.append(line)
                if len(self._stderr_tail) > 60:
                    self._stderr_tail = self._stderr_tail[-40:]
                if any(
                    kw in line.lower()
                    for kw in (
                        "downloading",
                        "pre-compiling",
                        "loading",
                        "reusing",
                        "separating",
                        "wrote",
                        "error",
                        "panic",
                    )
                ):
                    console.print(f"[dim]  [demucs-rs daemon] {line}[/dim]")

        threading.Thread(target=_read_stdout, daemon=True).start()
        threading.Thread(target=_read_stderr, daemon=True).start()

        # MCP JSON-RPC 2.0 handshake
        init_id = self._next_id()
        self._send_locked(
            {
                "jsonrpc": "2.0",
                "id": init_id,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-06-18",
                    "capabilities": {},
                    "clientInfo": {"name": "auto-vidub", "version": "1.0"},
                },
            }
        )
        deadline = time.monotonic() + 20.0
        while True:
            rem = deadline - time.monotonic()
            if rem <= 0:
                self._shutdown_locked()
                raise RuntimeError("Demucs-RS daemon handshake timeout (20s).")
            try:
                msg = self._stdout_q.get(timeout=min(0.2, rem))
            except queue.Empty:
                continue
            if msg is None:
                tail = "\n".join(self._stderr_tail[-15:])
                self._shutdown_locked()
                raise RuntimeError(f"Demucs-RS daemon thoát sớm lúc khởi tạo.\nStderr:\n{tail}")
            if msg.get("id") == init_id:
                if "error" in msg:
                    self._shutdown_locked()
                    raise RuntimeError(f"Demucs-RS daemon initialize error: {msg['error']}")
                break

        self._send_locked({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def _next_id(self) -> int:
        self._req_id += 1
        return self._req_id

    def _send_locked(self, payload: dict[str, Any]) -> None:
        assert self._proc is not None and self._proc.stdin is not None
        self._proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
        self._proc.stdin.flush()

    def separate_stems(
        self,
        input_wav: Path,
        model_name: str,
        stems: list[str],
        output_dir: Path,
        *,
        cancel_event: threading.Event | None = None,
    ) -> Path:
        """Run `separate_stems` on the persistent daemon, returning the path to `vocals.wav`."""
        with self._call_lock:
            self._start_locked()
            req_id = self._next_id()
            progress_token = f"sep-{req_id}"
            self._send_locked(
                {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "method": "tools/call",
                    "params": {
                        "name": "separate_stems",
                        "arguments": {
                            "input": str(input_wav.resolve()),
                            "model": model_name,
                            "stems": stems,
                            "output_dir": str(output_dir.resolve()),
                        },
                        "_meta": {"progressToken": progress_token},
                    },
                }
            )

            cancel_sent = False
            cancel_deadline: float | None = None
            last_logged_pct = -10.0

            while True:
                if cancel_event is not None and cancel_event.is_set() and not cancel_sent:
                    try:
                        self._send_locked(
                            {
                                "jsonrpc": "2.0",
                                "method": "notifications/cancelled",
                                "params": {"requestId": req_id},
                            }
                        )
                    except Exception:
                        self._shutdown_locked()
                        raise InterruptedError("Job đã bị hủy giữa chừng trong lúc chạy Demucs-RS.")
                    cancel_sent = True
                    cancel_deadline = time.monotonic() + 15.0

                if cancel_sent and cancel_deadline is not None and time.monotonic() > cancel_deadline:
                    self._shutdown_locked()
                    raise InterruptedError("Job đã bị hủy giữa chừng trong lúc chạy Demucs-RS.")

                try:
                    msg = self._stdout_q.get(timeout=0.2)
                except queue.Empty:
                    continue

                if msg is None:
                    tail = "\n".join(self._stderr_tail[-20:])
                    self._shutdown_locked()
                    if cancel_sent:
                        raise InterruptedError("Job đã bị hủy giữa chừng trong lúc chạy Demucs-RS.")
                    raise RuntimeError(f"Demucs-RS daemon bị ngắt đột ngột.\nStderr:\n{tail}")

                if msg.get("method") == "notifications/progress":
                    params = msg.get("params") or {}
                    pct = float(params.get("progress", 0.0))
                    note = str(params.get("message", "")).strip()
                    if pct >= last_logged_pct + 20.0 or pct >= 99.9:
                        last_logged_pct = pct
                        if note:
                            console.print(f"[dim]  [demucs-rs] {pct:5.1f}% — {note}[/dim]")
                    continue

                if msg.get("id") != req_id:
                    continue

                if cancel_sent:
                    raise InterruptedError("Job đã bị hủy giữa chừng trong lúc chạy Demucs-RS.")

                if "error" in msg:
                    raise RuntimeError(f"[Demucs-RS daemon] JSON-RPC error: {msg['error']}")

                result = msg.get("result") or {}
                if result.get("isError"):
                    parts = [
                        str(item.get("text", ""))
                        for item in (result.get("content") or [])
                        if isinstance(item, dict)
                    ]
                    err_text = " ".join(p for p in parts if p).strip() or str(result)
                    raise RuntimeError(f"[Demucs-RS daemon] {err_text}")

                rs_vocals = output_dir / "vocals.wav"
                if not rs_vocals.exists():
                    raise FileNotFoundError(
                        f"Demucs-RS daemon chạy xong nhưng không tìm thấy {rs_vocals}"
                    )
                return rs_vocals

    def _shutdown_locked(self) -> None:
        proc = self._proc
        self._proc = None
        if proc is None:
            return
        try:
            if proc.stdin is not None and not proc.stdin.closed:
                proc.stdin.close()
        except Exception:
            pass
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
        for stream in (proc.stdout, proc.stderr):
            if stream is not None:
                try:
                    stream.close()
                except Exception:
                    pass

    def shutdown(self) -> None:
        with self._call_lock:
            self._shutdown_locked()


def _get_or_create_daemon(bin_path: Path) -> DemucsRsDaemon:
    global _DAEMON_INSTANCE
    with _DAEMON_LOCK:
        if _DAEMON_INSTANCE is not None and _DAEMON_INSTANCE.bin_path != bin_path:
            _DAEMON_INSTANCE.shutdown()
            _DAEMON_INSTANCE = None
        if _DAEMON_INSTANCE is None:
            _DAEMON_INSTANCE = DemucsRsDaemon(bin_path)
        return _DAEMON_INSTANCE


def shutdown_demucs_rs_daemon() -> None:
    """Shut down the persistent demucs-rs daemon (if running) to immediately reclaim ~1.26 GB VRAM."""
    global _DAEMON_INSTANCE
    with _DAEMON_LOCK:
        if _DAEMON_INSTANCE is not None:
            was_alive = _DAEMON_INSTANCE.is_alive()
            _DAEMON_INSTANCE.shutdown()
            _DAEMON_INSTANCE = None
            if was_alive:
                console.print("[dim]Demucs-RS daemon đã tắt để giải phóng VRAM.[/dim]")


atexit.register(shutdown_demucs_rs_daemon)


def _write_vocals_and_no_vocals_streaming(
    raw_wav: Path,
    rs_vocals_wav: Path,
    out_vocals: Path,
    out_no_vocals: Path,
    *,
    block_frames: int = 65536,
) -> None:
    """Convert f32 vocals to PCM_16 and compute no_vocals = raw - vocals with 0-sample drift."""
    with (
        sf.SoundFile(str(raw_wav), mode="r") as f_raw,
        sf.SoundFile(str(rs_vocals_wav), mode="r") as f_voc,
    ):
        sr = int(f_raw.samplerate)
        ch = int(f_raw.channels)
        if int(f_voc.samplerate) != sr or int(f_voc.channels) != ch:
            raise RuntimeError(
                f"Demucs-RS output format mismatch: expected {sr}Hz/{ch}ch, "
                f"got {f_voc.samplerate}Hz/{f_voc.channels}ch"
            )

        with (
            sf.SoundFile(str(out_vocals), mode="w", samplerate=sr, channels=ch, subtype="PCM_16") as w_voc,
            sf.SoundFile(str(out_no_vocals), mode="w", samplerate=sr, channels=ch, subtype="PCM_16") as w_bg,
        ):
            while True:
                raw_block = f_raw.read(block_frames, dtype="float32", always_2d=True)
                n_raw = len(raw_block)
                if n_raw == 0:
                    break

                voc_block = f_voc.read(n_raw, dtype="float32", always_2d=True)
                n_voc = len(voc_block)
                if n_voc < n_raw:
                    pad = np.zeros((n_raw - n_voc, ch), dtype=np.float32)
                    voc_block = np.vstack([voc_block, pad]) if n_voc > 0 else pad
                elif n_voc > n_raw:
                    voc_block = voc_block[:n_raw]

                if not np.all(np.isfinite(voc_block)):
                    raise RuntimeError("Demucs-RS trả về giá trị NaN/Inf (lỗi GPU shader/Vulkan).")

                voc_clipped = np.clip(voc_block, -1.0, 1.0)
                bg_clipped = np.clip(raw_block - voc_clipped, -1.0, 1.0)
                w_voc.write(voc_clipped)
                w_bg.write(bg_clipped)


def _run_demucs_rs_oneshot(
    bin_path: Path,
    input_wav: Path,
    model_name: str,
    tmp_dir: Path,
    *,
    cancel_event: threading.Event | None = None,
) -> Path:
    """Fallback one-shot CLI runner for older demucs-rs binaries without `--mcp`."""
    cmd = [
        str(bin_path),
        str(input_wav),
        "-m",
        model_name,
        "-s",
        "vocals",
        "-o",
        str(tmp_dir),
    ]

    output_lines: list[str] = []
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
    )

    def _drain_output() -> None:
        assert proc.stdout is not None
        for raw_line in proc.stdout:
            line = raw_line.strip()
            if line:
                output_lines.append(line)
                if any(
                    kw in line.lower()
                    for kw in ("downloading", "pre-compiling", "loading", "separating", "wrote", "error", "panic")
                ):
                    console.print(f"[dim]  [demucs-rs] {line}[/dim]")

    reader_thread = threading.Thread(target=_drain_output, daemon=True)
    reader_thread.start()

    try:
        while proc.poll() is None:
            if cancel_event is not None and cancel_event.is_set():
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                raise InterruptedError("Job đã bị hủy giữa chừng trong lúc chạy Demucs-RS.")
            reader_thread.join(timeout=0.2)
        reader_thread.join(timeout=5.0)
    finally:
        if proc.stdout is not None:
            try:
                proc.stdout.close()
            except Exception:
                pass

    if proc.returncode != 0:
        tail = "\n".join(output_lines[-20:])
        raise RuntimeError(
            f"[Demucs-RS] Lỗi thoát mã {proc.returncode}.\n"
            f"Lệnh: {' '.join(cmd)}\n"
            f"Output:\n{tail}"
        )

    rs_vocals = tmp_dir / "vocals.wav"
    if not rs_vocals.exists():
        raise FileNotFoundError(f"Demucs-RS chạy xong nhưng không tìm thấy {rs_vocals}")
    return rs_vocals


def run_demucs_rs_single_file(
    input_wav: Path,
    out_vocals: Path,
    out_no_vocals: Path,
    tmp_dir: Path,
    cfg: AppConfig,
    *,
    cancel_event: threading.Event | None = None,
    label: str = "",
) -> str:
    """Run demucs-rs (persistent `--mcp` daemon when available) writing PCM_16 vocals & no_vocals."""
    model_name = cfg.stage1_separate.model.strip()
    if model_name not in SUPPORTED_DEMUCS_RS_MODELS:
        raise RuntimeError(
            f"Demucs-RS chỉ hỗ trợ {sorted(SUPPORTED_DEMUCS_RS_MODELS)}, không hỗ trợ model '{model_name}'."
        )

    bin_path = ensure_demucs_rs_binary(cfg)

    if tmp_dir.exists():
        shutil.rmtree(tmp_dir, ignore_errors=True)
    tmp_dir.mkdir(parents=True, exist_ok=True)

    use_daemon = bool(cfg.stage1_separate.demucs_rs_daemon) and supports_mcp(bin_path)
    mode_tag = "daemon --mcp" if use_daemon else "one-shot CLI"
    prefix = f"{label} · " if label else ""
    console.print(
        f"[cyan]Stage 1.2 (Demucs-RS {mode_tag}):[/cyan] {prefix}Chạy [bold]{model_name}[/bold] "
        f"trên [bold]Vulkan GPU[/bold] (`-s vocals`, tính `no_vocals = raw - vocals`)..."
    )

    if use_daemon:
        daemon = _get_or_create_daemon(bin_path)
        rs_vocals = daemon.separate_stems(
            input_wav,
            model_name,
            ["vocals"],
            tmp_dir,
            cancel_event=cancel_event,
        )
    else:
        rs_vocals = _run_demucs_rs_oneshot(
            bin_path,
            input_wav,
            model_name,
            tmp_dir,
            cancel_event=cancel_event,
        )

    _write_vocals_and_no_vocals_streaming(input_wav, rs_vocals, out_vocals, out_no_vocals)
    shutil.rmtree(tmp_dir, ignore_errors=True)
    return "vulkan-mcp" if use_daemon else "vulkan"
