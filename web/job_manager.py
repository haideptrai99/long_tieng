"""Single-active-job pipeline orchestrator with SSE event broadcasting and log capture."""

from __future__ import annotations

import asyncio
import contextlib
import io
import json
import queue
import re
import sys
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from src.config import (
    PROJECT_ROOT,
    AppConfig,
    get_video_workspace,
    load_config,
    slugify_video_name,
)
from src.stage1_demucs_rs import shutdown_demucs_rs_daemon
from src.stage1_separate import run_stage1
from src.stage2_transcribe import run_stage2
from src.stage3_auto_agy import (
    condense_overflow_with_agy,
    translate_all_batches_with_agy,
)
from src.stage3_translate import (
    apply_overflow,
    merge_translate,
    prepare_translate,
    validate_translate,
)
from src.stage4_tts import run_stage4
from src.stage5_sync import run_stage5
from src.stage6_mux import run_stage6

ANSI_RE = re.compile(r"\x1B\[[0-?]*[ -/]*[@-~]")

STAGE_LABELS: list[tuple[int, str]] = [
    (1, "Tách giọng & nhạc nền (Demucs GPU / Demucs-RS)"),
    (2, "Nhận diện & căn timestamp (TinyASR / WhisperX)"),
    (3, "Dịch ngữ cảnh tự động (agy.EXE)"),
    (4, "Tổng hợp giọng tiếng Việt (ZeroTTS)"),
    (5, "Khớp nhịp & xử lý tràn giờ (Sync Engine)"),
    (6, "Hòa âm Auto-Ducking & Xuất MP4 (FFmpeg)"),
]


class JobCreateRequest(BaseModel):
    video_path: str = Field(..., min_length=1)
    separate_engine: str = ""
    asr_engine: str = "tinyasr"
    voice: str = "quangminh"
    tts_device: str = "auto"
    tts_batch_size: int = Field(default=8, ge=1, le=64)
    skip_separate: bool = False
    embed_sub: bool = True
    force: bool = False
    start_from_stage: int = Field(default=1, ge=1, le=6)
    domain: str = ""
    tone: str = ""
    glossary: dict[str, str] = Field(default_factory=dict)


@dataclass
class StageProgress:
    stage: int
    name: str
    status: str = "pending"  # pending | running | done | skipped | error | cancelled
    duration_sec: float | None = None
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "stage": self.stage,
            "name": self.name,
            "status": self.status,
            "duration_sec": self.duration_sec,
            "detail": self.detail,
        }


@dataclass
class JobRecord:
    id: str
    slug: str
    video_path: Path
    video_name: str
    request: JobCreateRequest
    status: str = "queued"  # queued | running | completed | failed | cancelled
    current_stage: int = 0
    stages: list[StageProgress] = field(
        default_factory=lambda: [StageProgress(s, label) for s, label in STAGE_LABELS]
    )
    logs: list[dict[str, str]] = field(default_factory=list)
    error: str | None = None
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    started_at: str | None = None
    finished_at: str | None = None
    cancel_event: threading.Event = field(default_factory=threading.Event)

    def to_dict(self, include_logs: bool = True) -> dict[str, Any]:
        out: dict[str, Any] = {
            "id": self.id,
            "slug": self.slug,
            "video_name": self.video_name,
            "video_path": str(self.video_path),
            "separate_engine": self.request.separate_engine,
            "asr_engine": self.request.asr_engine,
            "voice": self.request.voice,
            "tts_device": self.request.tts_device,
            "tts_batch_size": self.request.tts_batch_size,
            "skip_separate": self.request.skip_separate,
            "embed_sub": self.request.embed_sub,
            "start_from_stage": self.request.start_from_stage,
            "status": self.status,
            "current_stage": self.current_stage,
            "stages": [s.to_dict() for s in self.stages],
            "error": self.error,
            "created_at": self.created_at,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "output_video_url": f"/api/projects/{self.slug}/video" if self.status == "completed" else None,
            "output_srt_url": f"/api/projects/{self.slug}/subtitle/vi" if self.status == "completed" else None,
        }
        if include_logs:
            out["logs"] = self.logs[-400:]
        return out


class _TeeWriter(io.TextIOBase):
    """Capture stdout/stderr lines while still writing to the original stream."""

    def __init__(self, orig: Any, on_line: Any) -> None:
        self._orig = orig
        self._on_line = on_line
        self._buf = ""

    def write(self, s: str) -> int:
        if self._orig:
            try:
                self._orig.write(s)
            except Exception:
                pass
        self._buf += s
        while "\n" in self._buf or "\r" in self._buf:
            idx_n = self._buf.find("\n")
            idx_r = self._buf.find("\r")
            candidates = [i for i in (idx_n, idx_r) if i != -1]
            cut = min(candidates)
            line = self._buf[:cut]
            self._buf = self._buf[cut + 1 :]
            cleaned = ANSI_RE.sub("", line).strip()
            if cleaned:
                self._on_line(cleaned)
        return len(s)

    def flush(self) -> None:
        if self._orig:
            try:
                self._orig.flush()
            except Exception:
                pass


class JobManager:
    """Single-active-job queue & SSE broadcaster protecting 4GB VRAM GPUs."""

    def __init__(self) -> None:
        self._jobs: dict[str, JobRecord] = {}
        self._job_order: list[str] = []
        self._queue: queue.Queue[str] = queue.Queue()
        self._lock = threading.Lock()
        self._subscribers: dict[str, list[tuple[asyncio.AbstractEventLoop, asyncio.Queue[dict[str, Any]]]]] = {}
        self._worker = threading.Thread(target=self._worker_loop, name="vidub-worker", daemon=True)
        self._worker.start()

    def _resolve_video_path(self, raw_path: str) -> Path:
        p = Path(raw_path)
        if not p.is_absolute():
            p = PROJECT_ROOT / p
        if p.exists():
            return p.resolve()

        # Maybe caller passed an existing workspace slug -> read video_path from stage1_meta.json
        cfg = load_config()
        ws = get_video_workspace(cfg, raw_path)
        meta_path = ws / "stage1_meta.json"
        if meta_path.exists():
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            vp = Path(meta.get("video_path", ""))
            if vp.exists():
                return vp.resolve()

        raise FileNotFoundError(f"Không tìm thấy file video: {raw_path}")

    def create_job(self, req: JobCreateRequest) -> JobRecord:
        video_path = self._resolve_video_path(req.video_path)
        slug = slugify_video_name(video_path)
        job_id = uuid.uuid4().hex[:8]
        record = JobRecord(
            id=job_id,
            slug=slug,
            video_path=video_path,
            video_name=video_path.name,
            request=req,
        )
        with self._lock:
            self._jobs[job_id] = record
            self._job_order.insert(0, job_id)
        self._queue.put(job_id)
        self._append_log(record, f"Đã đưa vào hàng đợi: {video_path.name} (slug: {slug}, giọng: {req.voice})")
        return record

    def list_jobs(self) -> list[dict[str, Any]]:
        with self._lock:
            return [self._jobs[jid].to_dict(include_logs=False) for jid in self._job_order]

    def get_job(self, job_id: str) -> JobRecord | None:
        with self._lock:
            return self._jobs.get(job_id)

    def cancel_job(self, job_id: str) -> bool:
        job = self.get_job(job_id)
        if not job:
            return False
        job.cancel_event.set()
        if job.status == "queued":
            job.status = "cancelled"
            job.finished_at = datetime.now(timezone.utc).isoformat()
            self._append_log(job, "Đã hủy job khi đang chờ trong hàng đợi.")
            self._broadcast(job.id, {"type": "status", "job": job.to_dict(include_logs=False)})
        else:
            self._append_log(job, "Đang gửi tín hiệu hủy job...")
        return True

    def subscribe(self, job_id: str, loop: asyncio.AbstractEventLoop) -> asyncio.Queue[dict[str, Any]]:
        q: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=200)
        with self._lock:
            self._subscribers.setdefault(job_id, []).append((loop, q))
        return q

    def unsubscribe(self, job_id: str, q: asyncio.Queue[dict[str, Any]]) -> None:
        with self._lock:
            subs = self._subscribers.get(job_id, [])
            self._subscribers[job_id] = [(lp, sq) for lp, sq in subs if sq is not q]

    def _broadcast(self, job_id: str, payload: dict[str, Any]) -> None:
        with self._lock:
            subs = list(self._subscribers.get(job_id, []))
        for loop, q in subs:
            try:
                loop.call_soon_threadsafe(self._safe_put, q, payload)
            except Exception:
                pass

    @staticmethod
    def _safe_put(q: asyncio.Queue[dict[str, Any]], payload: dict[str, Any]) -> None:
        if q.full():
            try:
                q.get_nowait()
            except Exception:
                pass
        try:
            q.put_nowait(payload)
        except Exception:
            pass

    def _append_log(self, job: JobRecord, line: str) -> None:
        entry = {
            "ts": datetime.now().strftime("%H:%M:%S"),
            "line": line,
        }
        job.logs.append(entry)
        if len(job.logs) > 1000:
            job.logs = job.logs[-800:]
        self._broadcast(job.id, {"type": "log", "entry": entry})

    def _set_stage(
        self,
        job: JobRecord,
        stage_num: int,
        status: str,
        *,
        duration_sec: float | None = None,
        detail: str = "",
    ) -> None:
        sp = job.stages[stage_num - 1]
        sp.status = status
        if duration_sec is not None:
            sp.duration_sec = round(duration_sec, 1)
        if detail:
            sp.detail = detail
        if status == "running":
            job.current_stage = stage_num
        self._broadcast(job.id, {"type": "status", "job": job.to_dict(include_logs=False)})

    def _check_cancel(self, job: JobRecord) -> None:
        if job.cancel_event.is_set():
            raise InterruptedError("Job đã bị hủy bởi người dùng.")

    def _worker_loop(self) -> None:
        while True:
            job_id = self._queue.get()
            job = self.get_job(job_id)
            if job is None or job.status == "cancelled":
                self._queue.task_done()
                continue
            try:
                self._run_job(job)
            finally:
                self._queue.task_done()

    def _run_job(self, job: JobRecord) -> None:
        cfg: AppConfig = load_config()
        ws = get_video_workspace(cfg, job.slug)
        req = job.request

        job.status = "running"
        job.started_at = datetime.now(timezone.utc).isoformat()
        self._broadcast(job.id, {"type": "status", "job": job.to_dict(include_logs=False)})

        tee_out = _TeeWriter(sys.stdout, lambda line: self._append_log(job, line))
        tee_err = _TeeWriter(sys.stderr, lambda line: self._append_log(job, line))

        def _force_for(stage_num: int) -> bool:
            return req.force or (req.start_from_stage > 1 and stage_num >= req.start_from_stage)

        try:
            with contextlib.redirect_stdout(tee_out), contextlib.redirect_stderr(tee_err):
                # --- STAGE 1 ---
                self._check_cancel(job)
                if req.start_from_stage > 1 and (ws / "vocals.wav").exists():
                    self._set_stage(job, 1, "skipped", detail="Dùng checkpoint sẵn có")
                else:
                    t0 = time.perf_counter()
                    sep_eng = (req.separate_engine or cfg.stage1_separate.engine or "demucs_py").strip().lower()
                    sep_label = (
                        "Bỏ qua Demucs"
                        if req.skip_separate
                        else ("Demucs-RS Vulkan" if sep_eng == "demucs_rs" else "Demucs PyTorch")
                    )
                    self._set_stage(job, 1, "running", detail=sep_label)
                    run_stage1(
                        job.video_path,
                        ws,
                        cfg,
                        engine=sep_eng,
                        skip_separate=req.skip_separate,
                        force=_force_for(1),
                        cancel_event=job.cancel_event,
                    )
                    if not cfg.stage1_separate.demucs_rs_keep_alive:
                        shutdown_demucs_rs_daemon()
                    self._set_stage(job, 1, "done", duration_sec=time.perf_counter() - t0, detail=sep_label)

                # --- STAGE 2 ---
                self._check_cancel(job)
                if req.start_from_stage > 2 and (ws / "source.json").exists():
                    self._set_stage(job, 2, "skipped", detail="Dùng checkpoint sẵn có")
                else:
                    t0 = time.perf_counter()
                    asr_label = "TinyASR CPU" if req.asr_engine.lower() == "tinyasr" else "WhisperX"
                    if req.asr_engine.lower() != "tinyasr":
                        # WhisperX CUDA cần ~2.2 GB VRAM; tắt demucs-rs daemon (~1.26 GB VRAM) để an toàn trên GPU 4 GB
                        shutdown_demucs_rs_daemon()
                    self._set_stage(job, 2, "running", detail=asr_label)
                    run_stage2(
                        ws / "vocals.wav",
                        ws,
                        cfg,
                        asr_engine=req.asr_engine,
                        force=_force_for(2),
                        cancel_event=job.cancel_event,
                    )
                    self._set_stage(job, 2, "done", duration_sec=time.perf_counter() - t0, detail=asr_label)

                # --- STAGE 3 (Auto agy.EXE) ---
                self._check_cancel(job)
                if req.start_from_stage > 3 and (ws / "translated_vi.json").exists():
                    self._set_stage(job, 3, "skipped", detail="Dùng checkpoint sẵn có")
                else:
                    t0 = time.perf_counter()
                    self._set_stage(job, 3, "running")
                    ctx_override: dict[str, Any] = {}
                    if req.domain.strip():
                        ctx_override["domain"] = req.domain.strip()
                    if req.tone.strip():
                        ctx_override["tone"] = req.tone.strip()
                    if req.glossary:
                        ctx_override["glossary"] = req.glossary

                    force_s3 = _force_for(3)
                    prepare_translate(
                        ws,
                        cfg,
                        force=force_s3,
                        context_override=ctx_override or None,
                    )
                    translate_all_batches_with_agy(
                        ws,
                        cfg,
                        force=force_s3,
                        on_log=lambda m: self._append_log(job, m),
                        cancel_event=job.cancel_event,
                    )
                    validate_translate(ws, cfg)
                    merge_translate(ws, cfg, force=True)
                    self._set_stage(job, 3, "done", duration_sec=time.perf_counter() - t0)

                # --- STAGE 4 & 5 (+ Auto Overflow Retry Loop) ---
                self._check_cancel(job)
                max_ov_rounds = cfg.stage3_translate.max_retries
                ov_round = 0

                if req.start_from_stage > 5 and (ws / "synced_vi_vocals.wav").exists():
                    self._set_stage(job, 4, "skipped", detail="Dùng checkpoint sẵn có")
                    self._set_stage(job, 5, "skipped", detail="Dùng checkpoint sẵn có")
                else:
                    while True:
                        self._check_cancel(job)
                        if req.start_from_stage <= 4 or ov_round > 0:
                            t0 = time.perf_counter()
                            self._set_stage(
                                job,
                                4,
                                "running",
                                detail=f"Vòng rút gọn #{ov_round}" if ov_round > 0 else f"Giọng {req.voice}",
                            )
                            run_stage4(
                                ws,
                                cfg,
                                voice=req.voice,
                                device=req.tts_device,
                                batch_size=req.tts_batch_size,
                                force=(_force_for(4) and ov_round == 0),
                            )
                            self._set_stage(job, 4, "done", duration_sec=time.perf_counter() - t0)
                        else:
                            self._set_stage(job, 4, "skipped", detail="Dùng checkpoint sẵn có")

                        self._check_cancel(job)
                        t0 = time.perf_counter()
                        self._set_stage(job, 5, "running")
                        sync_out = run_stage5(
                            ws,
                            cfg,
                            force=(_force_for(5) or ov_round > 0),
                        )

                        if "overflow_in" in sync_out and ov_round < max_ov_rounds:
                            ov_round += 1
                            self._append_log(
                                job,
                                f"[Auto-Loop] Phát hiện tràn giờ — tự động rút gọn Pass 2 (vòng {ov_round}/{max_ov_rounds})...",
                            )
                            condense_overflow_with_agy(
                                ws,
                                cfg,
                                on_log=lambda m: self._append_log(job, m),
                                cancel_event=job.cancel_event,
                            )
                            apply_overflow(ws, cfg)
                            continue

                        self._set_stage(
                            job,
                            5,
                            "done",
                            duration_sec=time.perf_counter() - t0,
                            detail=f"Hoàn tất ({ov_round} vòng rút gọn)" if ov_round else "0 overflow",
                        )
                        break

                # --- STAGE 6 ---
                self._check_cancel(job)
                t0 = time.perf_counter()
                self._set_stage(job, 6, "running")
                run_stage6(
                    job.video_path,
                    ws,
                    cfg,
                    skip_separate=req.skip_separate,
                    embed_sub=req.embed_sub,
                    force=True,
                )
                self._set_stage(job, 6, "done", duration_sec=time.perf_counter() - t0)

            job.status = "completed"
            job.finished_at = datetime.now(timezone.utc).isoformat()
            self._append_log(job, f"HOÀN TẤT TOÀN BỘ PIPELINE! Video: workspace/{job.slug}/video_vidub.mp4")

        except InterruptedError as exc:
            job.status = "cancelled"
            job.error = str(exc)
            job.finished_at = datetime.now(timezone.utc).isoformat()
            if 1 <= job.current_stage <= 6:
                job.stages[job.current_stage - 1].status = "cancelled"
            self._append_log(job, f"ĐÃ HỦY: {exc}")

        except Exception as exc:
            job.status = "failed"
            job.error = str(exc)
            job.finished_at = datetime.now(timezone.utc).isoformat()
            if 1 <= job.current_stage <= 6:
                job.stages[job.current_stage - 1].status = "error"
                job.stages[job.current_stage - 1].detail = str(exc)[:180]
            self._append_log(job, f"LỖI: {exc}")

        self._broadcast(job.id, {"type": "status", "job": job.to_dict(include_logs=False)})


job_manager = JobManager()
