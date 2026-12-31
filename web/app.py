"""FastAPI backend for Auto-ViDub Web Studio (REST + SSE + Static React SPA)."""

from __future__ import annotations

import asyncio
import json
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, PlainTextResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from src.config import PROJECT_ROOT, check_binary, load_config, slugify_video_name
from src.stage1_demucs_rs import check_demucs_rs_cli
from src.stage2_tinyasr import check_tinyasr_cli
from web.job_manager import JobCreateRequest, job_manager

VIDEO_EXTS = {".mp4", ".mkv", ".mov", ".webm", ".avi"}

ZEROTTS_VOICES = [
    {"id": "quangminh", "label": "Quang Minh", "gender": "Nam"},
    {"id": "huuduc", "label": "Hữu Đức", "gender": "Nam"},
    {"id": "giahuy", "label": "Gia Huy", "gender": "Nam"},
    {"id": "tiendat", "label": "Tiến Đạt", "gender": "Nam"},
    {"id": "maichi", "label": "Mai Chi", "gender": "Nữ"},
    {"id": "baotrang", "label": "Bảo Trang", "gender": "Nữ"},
    {"id": "hamy", "label": "Hà My", "gender": "Nữ"},
    {"id": "kimoanh", "label": "Kim Oanh", "gender": "Nữ"},
]

app = FastAPI(title="Auto-ViDub Web Studio", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


def _workspace_root() -> Path:
    cfg = load_config()
    ws = cfg.project.workspace_dir
    return ws if ws.is_absolute() else (PROJECT_ROOT / ws)


def _detect_gpu_label() -> str:
    try:
        import torch  # type: ignore[import-not-found]

        if torch.cuda.is_available():
            name = torch.cuda.get_device_name(0)
            vram = torch.cuda.get_device_properties(0).total_memory / (1024**3)
            return f"{name} ({vram:.1f} GB VRAM)"
    except Exception:
        pass
    return "CPU Fallback"


@app.get("/api/config")
def api_get_config() -> dict[str, Any]:
    cfg = load_config()
    ffmpeg_ok, _ = check_binary("ffmpeg")
    agy_found = bool(shutil.which(cfg.stage3_translate.agy_bin) or shutil.which("agy"))
    demucs_rs_ok, _ = check_demucs_rs_cli(cfg)
    tinyasr_ok, _ = check_tinyasr_cli()
    return {
        "voices": ZEROTTS_VOICES,
        "defaults": {
            "separate_engine": cfg.stage1_separate.engine,
            "asr_engine": cfg.stage2_transcribe.asr_engine,
            "voice": cfg.stage4_tts.voice,
            "tts_device": cfg.stage4_tts.device,
            "tts_batch_size": cfg.stage4_tts.batch_size,
            "skip_separate": False,
            "embed_sub": cfg.stage6_mux.embed_soft_sub,
            "domain": cfg.stage3_translate.default_context.domain,
            "tone": cfg.stage3_translate.default_context.tone,
            "glossary": cfg.stage3_translate.default_context.glossary,
            "agy_concurrency": cfg.stage3_translate.agy_concurrency,
        },
        "environment": {
            "gpu": _detect_gpu_label(),
            "ffmpeg": ffmpeg_ok,
            "agy": agy_found,
            "separate_engine": cfg.stage1_separate.engine,
            "demucs_rs_ready": demucs_rs_ok,
            "asr_engine": cfg.stage2_transcribe.asr_engine,
            "tinyasr_ready": tinyasr_ok,
            "whisper_model": cfg.stage2_transcribe.model_size,
            "tts_engine": cfg.stage4_tts.model_id,
        },
    }


@app.get("/api/demo-videos")
def api_demo_videos() -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    search_dirs = [
        ("video_demo", PROJECT_ROOT / "video_demo"),
        ("uploads", _workspace_root() / "_uploads"),
    ]
    for source_tag, folder in search_dirs:
        if not folder.exists():
            continue
        for f in sorted(folder.iterdir()):
            if f.is_file() and f.suffix.lower() in VIDEO_EXTS:
                items.append(
                    {
                        "name": f.name,
                        "path": str(f.relative_to(PROJECT_ROOT)).replace("\\", "/"),
                        "slug": slugify_video_name(f),
                        "size_mb": round(f.stat().st_size / (1024 * 1024), 2),
                        "source": source_tag,
                    }
                )

    # Also include 30s quick test clip if present
    clip30 = _workspace_root() / "_test_clip_30s.mp4"
    if clip30.exists():
        items.append(
            {
                "name": clip30.name,
                "path": str(clip30.relative_to(PROJECT_ROOT)).replace("\\", "/"),
                "slug": slugify_video_name(clip30),
                "size_mb": round(clip30.stat().st_size / (1024 * 1024), 2),
                "source": "test_clip",
            }
        )
    return items


@app.get("/api/projects")
def api_list_projects() -> list[dict[str, Any]]:
    ws_root = _workspace_root()
    if not ws_root.exists():
        return []

    projects: list[dict[str, Any]] = []
    for d in sorted(ws_root.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
        if not d.is_dir() or d.name.startswith("_"):
            continue

        meta_path = d / "stage1_meta.json"
        source_video = ""
        if meta_path.exists():
            try:
                source_video = json.loads(meta_path.read_text(encoding="utf-8")).get("video_path", "")
            except Exception:
                pass

        out_mp4 = d / "video_vidub.mp4"
        vi_srt = d / "vi.srt"
        src_srt = d / "source.srt"
        updated_ts = max((p.stat().st_mtime for p in d.iterdir()), default=d.stat().st_mtime)

        projects.append(
            {
                "slug": d.name,
                "source_video": source_video,
                "checkpoints": {
                    "stage1": (d / "vocals.wav").exists(),
                    "stage2": (d / "source.json").exists(),
                    "stage3": (d / "translated_vi.json").exists(),
                    "stage4": (d / "tts_raw" / "tts_manifest.json").exists(),
                    "stage5": (d / "synced_vi_vocals.wav").exists(),
                    "stage6": out_mp4.exists(),
                },
                "output_size_mb": round(out_mp4.stat().st_size / (1024 * 1024), 2) if out_mp4.exists() else None,
                "video_url": f"/api/projects/{d.name}/video" if out_mp4.exists() else None,
                "vi_srt_url": f"/api/projects/{d.name}/subtitle/vi" if vi_srt.exists() else None,
                "source_srt_url": f"/api/projects/{d.name}/subtitle/en" if src_srt.exists() else None,
                "updated_at": datetime.fromtimestamp(updated_ts, tz=timezone.utc).isoformat(),
            }
        )
    return projects


@app.post("/api/upload")
async def api_upload_video(file: UploadFile = File(...)) -> dict[str, Any]:
    if not file.filename:
        raise HTTPException(status_code=400, detail="Tên file không hợp lệ.")
    suffix = Path(file.filename).suffix.lower()
    if suffix not in VIDEO_EXTS:
        raise HTTPException(
            status_code=400,
            detail=f"Định dạng không hỗ trợ ({suffix}). Chỉ chấp nhận: {', '.join(sorted(VIDEO_EXTS))}",
        )

    upload_dir = _workspace_root() / "_uploads"
    upload_dir.mkdir(parents=True, exist_ok=True)

    safe_stem = re.sub(r"[^a-zA-Z0-9._-]+", "_", Path(file.filename).stem).strip("_") or "video"
    target = upload_dir / f"{safe_stem}{suffix}"

    # Stream write in 1 MB chunks to avoid high RAM usage on large videos
    total_bytes = 0
    with target.open("wb") as out_f:
        while True:
            chunk = await file.read(1024 * 1024)
            if not chunk:
                break
            out_f.write(chunk)
            total_bytes += len(chunk)

    return {
        "name": target.name,
        "path": str(target.relative_to(PROJECT_ROOT)).replace("\\", "/"),
        "slug": slugify_video_name(target),
        "size_mb": round(total_bytes / (1024 * 1024), 2),
    }


@app.post("/api/jobs")
def api_create_job(req: JobCreateRequest) -> dict[str, Any]:
    try:
        job = job_manager.create_job(req)
        return job.to_dict(include_logs=True)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/jobs")
def api_list_jobs() -> list[dict[str, Any]]:
    return job_manager.list_jobs()


@app.get("/api/jobs/{job_id}")
def api_get_job(job_id: str) -> dict[str, Any]:
    job = job_manager.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Không tìm thấy job.")
    return job.to_dict(include_logs=True)


@app.post("/api/jobs/{job_id}/cancel")
def api_cancel_job(job_id: str) -> dict[str, Any]:
    ok = job_manager.cancel_job(job_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Không tìm thấy job.")
    return {"cancelled": True, "job_id": job_id}


@app.get("/api/jobs/{job_id}/events")
async def api_job_events(job_id: str) -> StreamingResponse:
    job = job_manager.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Không tìm thấy job.")

    loop = asyncio.get_running_loop()
    q = job_manager.subscribe(job_id, loop)

    async def event_stream():
        try:
            # Send full initial snapshot
            init_payload = {"type": "snapshot", "job": job.to_dict(include_logs=True)}
            yield f"data: {json.dumps(init_payload, ensure_ascii=False)}\n\n"

            while True:
                try:
                    ev = await asyncio.wait_for(q.get(), timeout=15.0)
                    yield f"data: {json.dumps(ev, ensure_ascii=False)}\n\n"
                    if ev.get("type") == "status" and ev.get("job", {}).get("status") in {
                        "completed",
                        "failed",
                        "cancelled",
                    }:
                        break
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
                    if job.status in {"completed", "failed", "cancelled"}:
                        break
        finally:
            job_manager.unsubscribe(job_id, q)

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive"},
    )


@app.get("/api/projects/{slug}/video")
def api_project_video(slug: str, download: bool = Query(False)) -> FileResponse:
    video_file = _workspace_root() / slug / "video_vidub.mp4"
    if not video_file.exists():
        raise HTTPException(status_code=404, detail="Chưa có video_vidub.mp4 cho project này.")
    headers = (
        {"Content-Disposition": f'attachment; filename="{slug}_vidub.mp4"'}
        if download
        else None
    )
    return FileResponse(path=str(video_file), media_type="video/mp4", headers=headers)


@app.get("/api/projects/{slug}/subtitle/{lang}")
def api_project_subtitle(
    slug: str,
    lang: str,
    fmt: str = Query("srt", alias="format"),
) -> PlainTextResponse:
    filename = "vi.srt" if lang == "vi" else "source.srt"
    srt_file = _workspace_root() / slug / filename
    if not srt_file.exists():
        raise HTTPException(status_code=404, detail=f"Chưa có file {filename}.")
    content = srt_file.read_text(encoding="utf-8")
    if fmt == "vtt":
        vtt = "WEBVTT\n\n" + re.sub(
            r"(\d{2}:\d{2}:\d{2}),(\d{3})",
            r"\1.\2",
            content.replace("\r\n", "\n"),
        )
        return PlainTextResponse(vtt, media_type="text/vtt; charset=utf-8")
    return PlainTextResponse(
        content,
        media_type="application/x-subrip; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{slug}_{filename}"'},
    )


# Serve built React SPA (`frontend/dist`) when present
FRONTEND_DIST = PROJECT_ROOT / "frontend" / "dist"
if FRONTEND_DIST.exists():
    assets_dir = FRONTEND_DIST / "assets"
    if assets_dir.exists():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

    @app.get("/{full_path:path}")
    def serve_spa(full_path: str) -> FileResponse:
        if full_path.startswith("api/"):
            raise HTTPException(status_code=404, detail="API endpoint not found.")
        cand = FRONTEND_DIST / full_path
        if full_path and cand.is_file():
            return FileResponse(str(cand))
        return FileResponse(str(FRONTEND_DIST / "index.html"))
