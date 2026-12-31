"""Auto-ViDub Pipeline — CLI Entrypoint (Typer + Rich)."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from typing import Optional

import typer
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from src.config import (
    PROJECT_ROOT,
    check_binary,
    get_video_workspace,
    load_config,
    slugify_video_name,
)
from src.stage1_demucs_rs import check_demucs_rs_cli
from src.stage1_separate import run_stage1
from src.stage2_tinyasr import check_tinyasr_cli
from src.stage2_transcribe import run_stage2
from src.stage3_auto_agy import translate_all_batches_with_agy
from src.stage3_translate import (
    apply_overflow,
    merge_translate,
    prepare_translate,
    validate_translate,
)
from src.stage4_tts import run_stage4
from src.stage5_sync import run_stage5
from src.stage6_mux import run_stage6

app = typer.Typer(
    name="auto-vidub",
    help="Auto-ViDub Pipeline: Tự động tách giọng, tạo SRT, dịch ngữ cảnh & lồng tiếng Việt.",
    no_args_is_help=True,
)
console = Console()


def _resolve_video_path(video: Optional[Path]) -> Path:
    cfg = load_config()
    path = video or cfg.project.default_video
    if not path.is_absolute():
        path = PROJECT_ROOT / path
    return path


def _handle_not_implemented(exc: NotImplementedError) -> None:
    console.print(f"[yellow]Chưa triển khai:[/yellow] {exc}")
    raise typer.Exit(code=0)


@app.command("check-env")
def check_env(
    config: Optional[Path] = typer.Option(
        None, "--config", "-c", help="Đường dẫn tới file config.yaml."
    ),
) -> None:
    """Kiểm tra môi trường Windows: Python, FFmpeg, GPU, .env, config.yaml và video demo."""
    cfg = load_config(config)
    table = Table(title="Auto-ViDub Environment Check", show_header=True, header_style="bold cyan")
    table.add_column("Thành phần", style="bold")
    table.add_column("Trạng thái")
    table.add_column("Chi tiết")

    # Python
    py_ver = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    py_ok = sys.version_info >= (3, 12)
    table.add_row(
        "Python",
        "[green]OK[/green]" if py_ok else "[yellow]WARN[/yellow]",
        f"{py_ver} ({sys.executable})",
    )

    # FFmpeg & FFprobe
    for tool in ("ffmpeg", "ffprobe"):
        ok, detail = check_binary(tool)
        table.add_row(tool, "[green]OK[/green]" if ok else "[red]MISSING[/red]", detail)

    # Optional rubberband CLI
    rb_ok, rb_detail = check_binary("rubberband")
    table.add_row(
        "rubberband (optional)",
        "[green]OK[/green]" if rb_ok else "[dim]FALLBACK[/dim]",
        rb_detail if rb_ok else "Sẽ dùng FFmpeg atempo khi co giãn tốc độ",
    )

    # Demucs-RS native CLI
    drs_ok, drs_detail = check_demucs_rs_cli(cfg)
    table.add_row(
        "Demucs-RS CLI",
        "[green]OK[/green]" if drs_ok else "[yellow]ON-DEMAND[/yellow]",
        drs_detail,
    )

    # TinyASR native CLI
    ta_ok, ta_detail = check_tinyasr_cli()
    table.add_row(
        "TinyASR CLI",
        "[green]OK[/green]" if ta_ok else "[yellow]NOT BUILT[/yellow]",
        ta_detail,
    )

    # Config & .env & Prompts
    env_path = PROJECT_ROOT / ".env"
    cfg_path = config or (PROJECT_ROOT / "config.yaml")
    p1 = PROJECT_ROOT / cfg.project.prompts_dir / "stage3_translate.md"
    p2 = PROJECT_ROOT / cfg.project.prompts_dir / "stage3_condense.md"
    for label, p in (
        (".env", env_path),
        ("config.yaml", cfg_path),
        ("prompt Pass 1", p1),
        ("prompt Pass 2", p2),
    ):
        table.add_row(label, "[green]OK[/green]" if p.exists() else "[red]MISSING[/red]", str(p))

    # Demo video
    demo_path = _resolve_video_path(None)
    slug = slugify_video_name(demo_path)
    table.add_row(
        "Demo Video",
        "[green]OK[/green]" if demo_path.exists() else "[yellow]NOT FOUND[/yellow]",
        f"{demo_path} (slug: {slug})",
    )

    # Python libs readiness
    libs = ["typer", "rich", "pydantic", "yaml", "dotenv", "ffmpeg", "demucs", "whisperx", "zerotts", "pydub"]
    installed = [lib for lib in libs if importlib.util.find_spec(lib) is not None]
    missing = [lib for lib in libs if lib not in installed]
    table.add_row(
        "Python Packages",
        "[green]OK[/green]" if not missing else "[yellow]PARTIAL[/yellow]",
        f"Đã cài: {', '.join(installed) or 'none'} | Chưa cài: {', '.join(missing) or 'none'}",
    )

    # Torch / CUDA check
    if importlib.util.find_spec("torch") is not None:
        import torch  # type: ignore[import-not-found]

        if torch.cuda.is_available():
            gpu_name = torch.cuda.get_device_name(0)
            vram_gb = torch.cuda.get_device_properties(0).total_memory / (1024**3)
            table.add_row("CUDA / PyTorch", "[green]OK[/green]", f"{gpu_name} ({vram_gb:.1f} GB VRAM)")
        else:
            table.add_row("CUDA / PyTorch", "[yellow]CPU FALLBACK[/yellow]", "CUDA không khả dụng, sẽ chạy CPU")
    else:
        table.add_row("CUDA / PyTorch", "[dim]PENDING[/dim]", "Chưa cài torch (sẽ cài ở Phase 2)")

    console.print(table)
    console.print(
        Panel.fit(
            f"Workspace root: [bold]{(PROJECT_ROOT / cfg.project.workspace_dir)}[/bold]\n"
            f"Stage 1 Separate: [bold]{cfg.stage1_separate.engine}[/bold] ({cfg.stage1_separate.model}) | "
            f"Stage 2 ASR: [bold]{cfg.stage2_transcribe.asr_engine}[/bold] "
            f"(WhisperX: {cfg.stage2_transcribe.model_size}) | "
            f"ZeroTTS voice: [bold]{cfg.stage4_tts.voice}[/bold]",
            title="Active Configuration",
        )
    )


@app.command("separate")
def cmd_separate(
    video: Optional[Path] = typer.Option(None, "--video", "-v", help="Đường dẫn file video đầu vào."),
    separate_engine: Optional[str] = typer.Option(
        None, "--separate-engine", help="Engine tách giọng Stage 1: demucs_rs | demucs_py | auto."
    ),
    skip_separate: bool = typer.Option(False, "--skip-separate", help="Bỏ qua Demucs, giữ track gốc."),
    force: bool = typer.Option(False, "--force", help="Chạy lại kể cả khi đã có checkpoint."),
) -> None:
    """[Stage 1] Tách audio gốc thành vocals.wav và no_vocals.wav (Demucs-RS Vulkan GPU hoặc Demucs PyTorch)."""
    cfg = load_config()
    video_path = _resolve_video_path(video)
    ws = get_video_workspace(cfg, slugify_video_name(video_path))
    try:
        run_stage1(
            video_path,
            ws,
            cfg,
            engine=separate_engine,
            skip_separate=skip_separate,
            force=force,
        )
    except NotImplementedError as exc:
        _handle_not_implemented(exc)


@app.command("transcribe")
def cmd_transcribe(
    video: Optional[str] = typer.Option(
        None, "--video", "-v", help="Đường dẫn file video hoặc tên slug trong workspace/."
    ),
    asr_engine: Optional[str] = typer.Option(
        None, "--asr-engine", help="Engine ASR cho Stage 2: tinyasr | whisperx."
    ),
    force: bool = typer.Option(False, "--force", help="Chạy lại kể cả khi đã có checkpoint."),
) -> None:
    """[Stage 2] Nhận diện giọng nói & căn chỉnh timestamp (TinyASR mặc định hoặc WhisperX)."""
    cfg = load_config()
    if video is None:
        video_path = _resolve_video_path(None)
        slug = slugify_video_name(video_path)
    else:
        cand = Path(video)
        if cand.exists() or cand.suffix.lower() in {".mp4", ".mkv", ".mov", ".avi", ".webm"}:
            slug = slugify_video_name(cand)
        else:
            slug = video
    ws = get_video_workspace(cfg, slug)
    try:
        run_stage2(ws / "vocals.wav", ws, cfg, asr_engine=asr_engine, force=force)
    except NotImplementedError as exc:
        _handle_not_implemented(exc)


@app.command("prepare-translate")
def cmd_prepare_translate(
    video: str = typer.Option(..., "--video", "-v", help="Video slug trong thư mục workspace/."),
    batch_size: Optional[int] = typer.Option(None, "--batch-size", help="Số segment mỗi batch (20-25)."),
    force: bool = typer.Option(False, "--force", help="Ghi đè các batch đã tồn tại."),
) -> None:
    """[Stage 3] Chia source.json thành các file batch_XXX_in.json để dịch bằng Gemini."""
    cfg = load_config()
    ws = get_video_workspace(cfg, video)
    try:
        prepare_translate(ws, cfg, batch_size=batch_size, force=force)
    except NotImplementedError as exc:
        _handle_not_implemented(exc)


@app.command("validate-translate")
def cmd_validate_translate(
    video: str = typer.Option(..., "--video", "-v", help="Video slug trong thư mục workspace/."),
) -> None:
    """[Stage 3] Validate toàn bộ batch_XXX_out.json bằng Pydantic."""
    cfg = load_config()
    ws = get_video_workspace(cfg, video)
    try:
        validate_translate(ws, cfg)
    except NotImplementedError as exc:
        _handle_not_implemented(exc)


@app.command("merge-translate")
def cmd_merge_translate(
    video: str = typer.Option(..., "--video", "-v", help="Video slug trong thư mục workspace/."),
    force: bool = typer.Option(False, "--force", help="Ghi đè translated_vi.json và vi.srt."),
) -> None:
    """[Stage 3] Gộp các batch đã duyệt thành translated_vi.json và vi.srt."""
    cfg = load_config()
    ws = get_video_workspace(cfg, video)
    try:
        merge_translate(ws, cfg, force=force)
    except NotImplementedError as exc:
        _handle_not_implemented(exc)


@app.command("apply-overflow")
def cmd_apply_overflow(
    video: str = typer.Option(..., "--video", "-v", help="Video slug trong thư mục workspace/."),
) -> None:
    """[Stage 3] Validate overflow_out.json và cập nhật lại câu rút gọn vào translated_vi.json."""
    cfg = load_config()
    ws = get_video_workspace(cfg, video)
    try:
        apply_overflow(ws, cfg)
    except NotImplementedError as exc:
        _handle_not_implemented(exc)


@app.command("auto-translate")
def cmd_auto_translate(
    video: str = typer.Option(..., "--video", "-v", help="Video slug trong thư mục workspace/."),
    force: bool = typer.Option(False, "--force", help="Dịch lại kể cả khi đã có batch_XXX_out.json."),
) -> None:
    """[Stage 3] Tự động dịch toàn bộ batch bằng agy.EXE (chạy song song, không cần API key)."""
    cfg = load_config()
    ws = get_video_workspace(cfg, video)
    translate_all_batches_with_agy(ws, cfg, force=force)


@app.command("web")
def cmd_web(
    host: Optional[str] = typer.Option(None, "--host", help="Địa chỉ lắng nghe (mặc định 127.0.0.1)."),
    port: Optional[int] = typer.Option(None, "--port", help="Cổng HTTP (mặc định 8000)."),
) -> None:
    """Khởi chạy giao diện Web Studio (FastAPI + React SPA)."""
    import uvicorn

    cfg = load_config()
    bind_host = host or cfg.web.host
    bind_port = port or cfg.web.port
    console.print(
        Panel.fit(
            f"Auto-ViDub Web Studio đang chạy tại: [bold cyan]http://{bind_host}:{bind_port}[/bold cyan]\n"
            f"Nhấn [bold]Ctrl+C[/bold] để dừng server.",
            title="Web Studio",
        )
    )
    uvicorn.run("web.app:app", host=bind_host, port=bind_port, reload=False)


@app.command("tts")
def cmd_tts(
    video: str = typer.Option(..., "--video", "-v", help="Video slug trong thư mục workspace/."),
    voice: Optional[str] = typer.Option(
        None, "--voice", help="Giọng đọc ZeroTTS (quangminh, huuduc, giahuy, tiendat, maichi, baotrang, hamy, kimoanh)."
    ),
    tts_device: Optional[str] = typer.Option(
        None, "--tts-device", help="Thiết bị chạy ZeroTTS: auto | cuda | cpu."
    ),
    tts_batch_size: Optional[int] = typer.Option(
        None, "--tts-batch-size", min=1, max=64, help="Batch size cho synthesize_batch trên GPU (mặc định 8)."
    ),
    force: bool = typer.Option(False, "--force", help="Sinh lại toàn bộ audio TTS."),
) -> None:
    """[Stage 4] Tổng hợp giọng đọc tiếng Việt cục bộ bằng ZeroTTS và cắt khoảng lặng thừa."""
    cfg = load_config()
    ws = get_video_workspace(cfg, video)
    try:
        run_stage4(
            ws,
            cfg,
            voice=voice,
            device=tts_device,
            batch_size=tts_batch_size,
            force=force,
        )
    except NotImplementedError as exc:
        _handle_not_implemented(exc)


@app.command("sync")
def cmd_sync(
    video: str = typer.Option(..., "--video", "-v", help="Video slug trong thư mục workspace/."),
    force: bool = typer.Option(False, "--force", help="Chạy lại bước căn chỉnh thời lượng."),
) -> None:
    """[Stage 5] Khớp nhịp (Gap Borrowing + Time-Stretching) và xuất overflow_in.json nếu tràn."""
    cfg = load_config()
    ws = get_video_workspace(cfg, video)
    try:
        run_stage5(ws, cfg, force=force)
    except NotImplementedError as exc:
        _handle_not_implemented(exc)


@app.command("mux")
def cmd_mux(
    video: Optional[Path] = typer.Option(None, "--video", "-v", help="Đường dẫn file video gốc."),
    skip_separate: bool = typer.Option(False, "--skip-separate", help="Trộn với track gốc đã giảm âm."),
    embed_sub: Optional[bool] = typer.Option(None, "--embed-sub/--no-embed-sub", help="Nhúng soft-sub vi.srt."),
    force: bool = typer.Option(False, "--force", help="Xuất lại file video_vidub.mp4."),
) -> None:
    """[Stage 6] Hòa âm Auto-Ducking và mux ra video_vidub.mp4."""
    cfg = load_config()
    video_path = _resolve_video_path(video)
    ws = get_video_workspace(cfg, slugify_video_name(video_path))
    try:
        run_stage6(video_path, ws, cfg, skip_separate=skip_separate, embed_sub=embed_sub, force=force)
    except NotImplementedError as exc:
        _handle_not_implemented(exc)


if __name__ == "__main__":
    app()
