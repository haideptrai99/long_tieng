# Auto-ViDub Pipeline — Checklist Triển khai (Todo)

## Phase 1 — Setup & Scaffolding
- [x] Kiểm tra `ffmpeg`, `ffprobe`, Python 3.12+ và GPU trên Windows
- [x] Kiểm tra thông số video demo (`video_demo/The Home Repo The effortless multi-repo agent setup.mp4`)
- [x] Tạo `.env`, `.env.example`, `.gitignore`
- [x] Tạo cấu trúc thư mục (`prompts/`, `src/`, `workspace/`)
- [x] Tạo `config.yaml` và `requirements.txt`
- [x] Tạo 2 file prompt chuẩn (`prompts/stage3_translate.md`, `prompts/stage3_condense.md`)
- [x] Tạo `src/config.py`, các stub `src/stage1_separate.py`..`src/stage6_mux.py`, và khung CLI `main.py` (`check-env`)
- [x] Khởi tạo `.venv`, cài core CLI dependencies và chạy test `main.py check-env`
- [x] Tạo `PROJECT_STATE.md` và `todo.md`

## Phase 2 — Audio Separation & ASR (Stage 1 & 2)
- [x] Cài đặt `torch==2.6.0+cu124`, `torchaudio==2.6.0+cu124`, `torchvision==0.21.0+cu124` (hỗ trợ gốc GTX 1050 Ti `sm_61`), `ffmpeg-python`, `soundfile`, `demucs`, `whisperx`
- [x] Triển khai `src/stage1_separate.py` (WAV 44.1kHz stereo + `demucs htdemucs` GPU anti-OOM `--segment 5 → 4 → 3 → CPU` + `--skip-separate` + checkpoint)
- [x] Triển khai `src/stage2_transcribe.py` (WhisperX GPU `cuda int8` + `batch_size <= 2` chống WDDM thrashing + `whisperx.align()` + Smart Segmentation + CPU fallback)
- [x] Kiểm thử xuất `source.json` & `source.srt` trên clip 30s (`test_clip_30s`) và full video demo 8p53s (113 segments)

## Phase 3 — Translation Pipeline (Stage 3)
- [x] Triển khai `src/stage3_translate.py` với Pydantic validator (`prepare-translate`, `validate-translate`, `merge-translate`, `apply-overflow`)
- [x] Triển khai `src/stage3_auto_agy.py` và lệnh CLI `auto-translate` (gọi `agy.EXE` song song 3 luồng cho Pass 1 & Pass 2 kèm auto-retry)
- [x] Chạy dịch thành công 5/5 batch (113/113 segments) cho full video demo và test `auto-translate` PASS 8/8 trên `test_clip_30s`

## Phase 4 — TTS & Sync Engine (Stage 4 & 5)
- [x] Chuyển đổi Stage 4 sang **`zeroweight-ai/ZeroTTS`** (100% offline 48kHz, 8 giọng Việt, thay thế `edge-tts` bị rate-limit `close code 1006`) + `pydub` silence trimming + content-hash cache (`tts_manifest.json`)
- [x] Triển khai `src/stage5_sync.py` (Gap Borrowing + `pyrubberband`/FFmpeg `atempo` + xuất `overflow_in.json` khi $R > 1.25\times$ + ghép `synced_vi_vocals.wav`)
- [x] Kiểm thử trọn vẹn vòng lặp Overflow Retry (Pass 2) trên `test_clip_30s` và chạy ZeroTTS + Sync trên full video demo (113/113 segments đạt `1.00x`, 0 overflow)

## Phase 5 — Mixing & End-to-End Test (Stage 6)
- [x] Triển khai `src/stage6_mux.py` (`loudnorm -14.0 LUFS`, `sidechaincompress` Auto-Ducking, `alimiter`, mux `-c:v copy` + soft-sub `vi.srt`)
- [x] Xuất và kiểm chứng thành công full video demo `video_vidub.mp4` (`88.47 MB`, `533.30s`, H.264 + AAC `vie` + `mov_text` `vie`) bằng `ffprobe`

## Phase 6 — Auto-ViDub Web Studio (1-Click Full-Auto)
- [x] Cài đặt `fastapi`, `uvicorn[standard]`, `python-multipart` vào `.venv`
- [x] Triển khai `web/job_manager.py` (Single-Active-Job Queue bảo vệ VRAM 4 GB, SSE log broadcaster, Cancel, Resumable `start_from_stage`, tự chạy Pass 2 Overflow Loop)
- [x] Triển khai `web/app.py` (REST API, SSE, streaming upload, HTTP Range video streaming, WebVTT/SRT subtitles, serve tĩnh `frontend/dist/`)
- [x] Xây dựng và build Frontend React 19 + Vite + TypeScript + Tailwind CSS v4 (`frontend/` → `frontend/dist/`)
- [x] Tạo launcher 1-click `start_web.bat` (chuẩn Windows CRLF, tự dọn cổng 8000 cũ + mở trình duyệt) và `stop_web.bat`
- [x] Tích hợp giới hạn CPU tối đa 80% (`SetProcessAffinityMask` + `BELOW_NORMAL_PRIORITY_CLASS` + `ZeroTTS` threads + FFmpeg `-threads`)
- [x] Tích hợp `zerotts.normalize_vi_text()` vào Stage 4 + cập nhật prompt đồng nhất 100% `vi_text`/`tts_text` & `syllables_per_sec: 4.8`
- [x] Kiểm thử live giao diện Web Studio tại `http://127.0.0.1:8000` (HTTP 200 tất cả API, 0 lỗi console, xem trước & tải video mượt)
- [x] Cập nhật đồng bộ toàn bộ tài liệu (`PRD_Auto_ViDub_Pipeline.md` v3.0, `PRD_Auto_ViDub_Web_Studio.md`, `PROJECT_STATE.md`, `README.md`, `todo.md`)

## Phase 7 — ZeroTTS 0.3.0 GPU + `synthesize_batch` (`feat/zerotts-gpu`)
- [x] Tạo git worktree tách biệt `D:\long_tieng-zerotts-gpu` (branch `feat/zerotts-gpu`), cô lập `.venv` riêng, giữ nguyên `main`
- [x] Clone `zeroweight-ai/ZeroTTS` (`0.3.0`) vào `vendor/ZeroTTS` (gitignored), cài editable `pip install -e "vendor/ZeroTTS[torch]"` với `torch==2.6.0+cu124` (GTX 1050 Ti `sm_61`)
- [x] Nâng cấp `src/config.py`, `config.yaml`, `main.py` thêm `stage4_tts.device` (`auto`/`cuda`/`cpu`), `batch_size` (`8`), `gpu_fallback_batches` (`[8, 4, 2, 1]`) và cờ CLI `--tts-device`, `--tts-batch-size`
- [x] Nâng cấp `src/stage4_tts.py` dùng PyTorch GPU + `synthesize_batch`, tự dọn VRAM trước/sau Stage 4, tự hạ batch `8 → 4 → 2 → 1 → CPU ONNX` khi OOM
- [x] Cập nhật Web Studio (`web/app.py`, `web/job_manager.py`, `frontend/src/api.ts`, `frontend/src/components/UploadConfigCard.tsx`) thêm bộ chọn Thiết bị ZeroTTS & Batch size GPU và build `frontend/dist/` (0 lỗi TS)
- [x] Cập nhật `start_web.bat` & `stop_web.bat` (chuẩn CRLF, mặc định cổng `8001` tránh đụng cổng `8000` của `main`, hỗ trợ biến `PORT`)
- [x] Benchmark thực tế trên GTX 1050 Ti (`test_clip_30s`, 8 câu): GPU `batch=8` ~3s synthesis (8.2s tổng) vs CPU ONNX ~49s synthesis (~16× nhanh hơn), 0 OOM, cache hit 8/8
- [x] Tối ưu Stage 5 (`src/stage5_sync.py`): thay thế vòng lặp `pydub.AudioSegment.overlay` bằng **NumPy in-place mixing** (`soundfile` + `scipy` resample fallback) & song song hóa time-stretching (`ThreadPoolExecutor`), rút thời gian ghép 113 segments (8p53s) từ **~91s xuống 3.24s** (~28× nhanh hơn; `test_clip_30s`: **0.20s**)
- [x] Triển khai **Chunked Demucs** cho Stage 1 (`src/stage1_separate.py`, `chunk_sec: 600`, `chunk_overlap_sec: 2.0`, checkpoint từng chunk, streaming crossfade merge, hỗ trợ `cancel_event`) chống tràn RAM cho video dài (> 10 phút); kiểm thử PASS 0-sample drift (`1,323,008` frames)
- [x] Fix bug khớp giọng & phụ đề: thêm `min_target_syllables` (80%–100%) ở Stage 3 + **Gentle Slowdown (`0.85×`)**, cân bằng điểm đặt (`actual_start`) & tự động đồng bộ `vi.srt` ở Stage 5; kiểm thử full demo `The Home Repo` (113 câu): **112/113 (99.1%)** khớp chuẩn `[0.85–1.15]`, `0/113` câu hụt `< 0.80`, dead air **1.37s → 0.11s**
- [x] Đồng bộ toàn bộ 5 file tài liệu (`PROJECT_STATE.md`, `PRD_Auto_ViDub_Pipeline.md`, `PRD_Auto_ViDub_Web_Studio.md`, `todo.md`, `README.md`)

## Phase 8 — Stage 2 TinyASR Rust SIMD INT4 (`feat/tinyasr-new`)
- [x] Clone `dkaraush/tinyasr` vào `vendor/tinyasr` (gitignored) và thêm `tools/tinyasr_cli/target/` vào `.gitignore`
- [x] Tạo crate Rust không phụ thuộc ngoài `tools/tinyasr_cli` (`Cargo.toml` + `src/main.rs`) dùng `tinyasr::Transcription` streaming 1s/chunk PCM 16kHz f32 + `--threads`/`--beam`/`--context`, build release với `RUSTFLAGS="-C target-cpu=native"`
- [x] Bổ sung `asr_engine` (`"tinyasr"` mặc định | `"whisperx"`), `tinyasr_beam`, `tinyasr_models_dir` và override `ASR_ENGINE` vào `src/config.py`, `config.yaml`, `.env.example`
- [x] Triển khai `src/stage2_tinyasr.py` (ánh xạ ngôn ngữ, tự động giải nén từ `vendor/tinyasr/models/` hoặc tải on-demand từ HuggingFace/GitHub vào `vendor/tinyasr_models/`, FFmpeg PCM 16kHz f32, subprocess hỗ trợ `cancel_event` và giới hạn CPU)
- [x] Tích hợp dual-engine (`tinyasr` / `whisperx` / `auto`) vào `src/stage2_transcribe.py`, CLI (`main.py transcribe --asr-engine`, `check-env`) và Web Studio (`web/app.py`, `web/job_manager.py`, `frontend/`) + rebuild `frontend/dist/` (0 lỗi TS)
- [x] Benchmark & kiểm chứng thực tế trên `The Home Repo` (8p53s): TinyASR **27.81s** decode (**29.55s** tổng, `RTF = 0.052`, **0 MB VRAM**, 116 segments) nhanh gấp **~4.5×** WhisperX (`~2p14s`); kiểm chứng WhisperX fallback PASS trên `test_clip_30s`
- [x] Đồng bộ toàn bộ tài liệu (`.env.example`, `README.md`, `PROJECT_STATE.md`, `PRD_Auto_ViDub_Pipeline.md` v3.2, `PRD_Auto_ViDub_Web_Studio.md` v1.2, `todo.md`)

## Phase 9 — Stage 1 Dual-Engine `demucs-rs` (`feat/demucs-rs`)
- [x] Triển khai `src/stage1_demucs_rs.py`: tự động tải prebuilt Windows `nikhilunni/demucs-rs` (`v0.3.4`) vào `vendor/demucs_rs/demucs.exe`, chạy `-m htdemucs -s vocals` trên Vulkan GPU, streaming NumPy xuất `vocals.wav` & `no_vocals.wav = raw - vocals` chuẩn `PCM_16` (0-sample drift), hỗ trợ `cancel_event`
- [x] Tích hợp dual-engine (`demucs_py` | `demucs_rs` | `auto`) + auto-fallback về `demucs_py` trong `src/stage1_separate.py`, `src/config.py`, `config.yaml`, `.env.example`, `main.py` (`--separate-engine`, `check-env`), và `setup_worktree.ps1`
- [x] Benchmark thực tế trên GTX 1050 Ti 4 GB VRAM (`test_clip_30s`): `demucs_rs` Vulkan **59.32s** (0 OOM, lần đầu cold run 252.8s gồm tải binary+model+compile shader) vs `demucs_py` CUDA **16.49s** (~3.6× nhanh hơn) → giữ `demucs_py` mặc định, `demucs_rs` làm engine thứ 2
- [x] Tích hợp dropdown chọn Stage 1 Engine vào Web Studio (`web/app.py`, `web/job_manager.py`, `frontend/src/api.ts`, `frontend/src/components/UploadConfigCard.tsx`) và build `frontend/dist/` (0 lỗi TS)
- [x] Kiểm chứng API `/api/config`, streaming 0-sample drift & reconstruction, `main.py check-env`, và đồng bộ tài liệu
- [x] Nâng cấp `demucs-rs` lên chế độ **Persistent Daemon (`demucs --mcp`)** build từ `vendor/demucs-rs` (`main`, `lto = true`, `opt-level = 3`) + `DemucsRsDaemon` JSON-RPC (`notifications/progress`, `notifications/cancelled`, tự động `shutdown_demucs_rs_daemon()` nhả VRAM trước WhisperX / `atexit`)
- [x] Benchmark trên `I made a FREE alternative to ElevenLabs (Google Antigravity).mp4` (3p51s / `230.97s`, GTX 1050 Ti): `demucs_rs` Cold **164.43s** → Warm Daemon **104.24s** (**tiết kiệm 60.20s**, 0-sample drift, `vocals corr = 0.9953`, nhả VRAM `2322 → 895 MiB`) vs `demucs_py` CUDA **55.03s** (~1.89× nhanh hơn)
