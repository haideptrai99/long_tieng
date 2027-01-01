# PROJECT_STATE — Auto-ViDub Pipeline & Web Studio

**Cập nhật lần cuối:** 2026-12-31  
**Phiên bản PRD đồng bộ:** v3.3 (`PRD_Auto_ViDub_Pipeline.md`)  
**Trạng thái dự án:** **HOÀN THÀNH TOÀN BỘ 9 PHASE — BAO GỒM STAGE 1 DUAL-ENGINE DEMUCS-RS (`--mcp` DAEMON) / PYTORCH (`feat/demucs-rs`), STAGE 2 TINYASR RUST SIMD, ZEROTTS GPU/BATCH & STAGE 5 NUMPY SYNC**

---

## 1. Thông tin Môi trường (Windows)
- **Workspace (Worktree):** `d:\long_tieng-demucs-rs` (branch `feat/demucs-rs`, tách biệt với `d:\long_tieng` `main`)
- **Demucs-RS Source & Native CLI:** `vendor/demucs-rs` (gitignored, clone từ `https://github.com/nikhilunni/demucs-rs` `main`, Apache-2.0) + Rust release binary `vendor/demucs_rs/demucs.exe` (`lto = true`, `opt-level = 3`, hỗ trợ persistent `--mcp` daemon trên Vulkan 1.4.312)
- **ZeroTTS Source:** `vendor/ZeroTTS` (gitignored, clone từ `https://github.com/zeroweight-ai/ZeroTTS`, `zerotts==0.3.0` cài editable `pip install -e "vendor/ZeroTTS[torch]"`)
- **TinyASR Source & Native CLI:** `vendor/tinyasr` (gitignored, clone từ `https://github.com/dkaraush/tinyasr`, Apache-2.0) + Rust CLI `tools/tinyasr_cli/target/release/tinyasr_cli.exe` (`cargo 1.101.0` / `rustc 1.101.0`, build với `RUSTFLAGS="-C target-cpu=native"`) + model giải nén tại `vendor/tinyasr_models/`
- **Python:** `3.12.10` (môi trường ảo `.venv/` độc lập — đã cài đầy đủ AI/Audio + FastAPI/Uvicorn + `zerotts[torch]`)
- **Node.js & npm:** `v24.16.0` / `12.2.3` (dùng để build `frontend/` → `frontend/dist/`)
- **FFmpeg & FFprobe:** `9.0.2-full_build-www.gyan.dev` (trên `PATH`)
- **Antigravity CLI:** `agy.EXE` (`C:\Users\haidaica\.gemini\bin\agy.EXE`) — chạy headless dịch tự động Stage 3
- **GPU:** `NVIDIA GeForce GTX 1050 Ti` (4.0 GB VRAM, Pascal `sm_61`) với `torch==2.6.0+cu124`, `torchaudio==2.6.0+cu124`, `torchvision==0.21.0+cu124`

---

## 2. Trạng thái các Phase
| Phase | Nội dung | Trạng thái | Ghi chú kiểm chứng |
| :--- | :--- | :--- | :--- |
| **Phase 1** | Setup & Scaffolding (`.env`, `config.yaml`, `requirements.txt`, `prompts/`, `src/`, `main.py`) | **Done** | `main.py check-env` PASS |
| **Phase 2** | Stage 1 (Demucs GPU anti-OOM) & Stage 2 (WhisperX GPU `int8` + Smart Segmentation) | **Done** | Full 8p53s: Demucs **1p38s** (0 OOM), WhisperX **2p14s** (113 segments) |
| **Phase 3** | Stage 3 (`prepare/validate/merge/apply-overflow` + `auto-translate` bằng `agy.EXE`) | **Done** | 5/5 batch (113/113 câu) PASS; `auto-translate` 8/8 PASS trong 21s |
| **Phase 4** | Stage 4 (**ZeroTTS offline 48kHz**) & Stage 5 (Gap Borrowing + Time-Stretching + Overflow Retry) | **Done** | 113/113 câu ZeroTTS (`quangminh`) 0 lỗi; **113/113 câu đạt `1.00x`** (0 overflow) |
| **Phase 5** | Stage 6 (`loudnorm` + `sidechaincompress` Auto-Ducking + Mux `-c:v copy` + soft-sub) | **Done** | Xuất `video_vidub.mp4` (`88.47 MB`, `533.30s`) trong 51s |
| **Phase 6** | **Auto-ViDub Web Studio** (FastAPI + React/Vite/Tailwind SPA + `agy.EXE` 3 luồng + `.bat` launchers) | **Done** | Build `frontend/dist/` (0 lỗi TS); kiểm thử live & API PASS |
| **Phase 7** | **ZeroTTS 0.3.0 GPU + `synthesize_batch`, Stage 5 NumPy Sync & Stage 1 Chunked Demucs** (`model.safetensors`, OOM fallback, NumPy in-place mixing, chunk 600s + crossfade 2s) | **Done** | GTX 1050 Ti: Stage 4 GPU `batch=8` **~3s** vs CPU **~49s** (~16×); Stage 5 (113 câu): **~91s → 3.24s** (~28×); Stage 1 Chunked Demucs PASS 0-sample drift (`1,323,008` frames) |
| **Phase 8** | **Stage 2 TinyASR Rust SIMD INT4 (Mặc định, Song song WhisperX)** (`tools/tinyasr_cli`, `src/stage2_tinyasr.py`, auto-gunzip/download model, CLI `--asr-engine`, Web Studio dropdown) | **Done** | Full 8p53s (`533.2s`): TinyASR **27.81s** decode (**29.55s** tổng, `RTF = 0.052`, **0 MB VRAM**, 116 segments) vs WhisperX **~2p14s** (~4.5× nhanh hơn); WhisperX fallback PASS trên `test_clip_30s` |
| **Phase 9** | **Stage 1 Dual-Engine `demucs-rs` (`--mcp` Persistent Daemon Vulkan GPU) song song PyTorch Demucs** (`src/stage1_demucs_rs.py`, build `vendor/demucs-rs` `main` có `--mcp`, `DemucsRsDaemon` giữ sẵn shader/model + `notifications/progress`/`cancelled` + auto-shutdown nhả VRAM, streaming `raw - vocals` 0-sample drift, CLI `--separate-engine`, Web Studio dropdown) | **Done** | GTX 1050 Ti 4 GB (`I made a FREE alternative to ElevenLabs`, 3p51s / `230.97s`): `demucs_rs` Cold **164.43s** → Warm Daemon **104.24s** (**tiết kiệm 60.20s**, `RTF 0.451`, `vocals corr 0.9953`, 0-sample drift, nhả VRAM `2322→895 MiB`) vs `demucs_py` CUDA **55.03s** (`RTF 0.238`, ~1.89× nhanh hơn) → giữ `demucs_py` mặc định, `demucs_rs` daemon làm engine thứ 2 |

---

## 3. Kiến trúc Runtime & Tối ưu đã Áp dụng
- **Stage 1 (`src/stage1_separate.py` & `src/stage1_demucs_rs.py`):** Hỗ trợ dual-engine qua `stage1_separate.engine` (`"demucs_py"` mặc định | `"demucs_rs"` | `"auto"`):
  - **`demucs_py` (mặc định trên NVIDIA CUDA):** Demucs `htdemucs` trên GPU GTX 1050 Ti với `PYTORCH_CUDA_ALLOC_CONF=max_split_size_mb:128`, `--shifts 0`, `--overlap 0.15`, `-j 1`, `--segment 5` (tự động fallback `5s → 4s → 3s → CPU`). Nhanh gấp **~1.89×** `demucs_rs` Warm Daemon (`55.03s` vs `104.24s` trên video 3p51s) và **~3.6×** one-shot (`16.49s` vs `59.32s` trên clip 30s).
  - **`demucs_rs` (`nikhilunni/demucs-rs`, Rust/Burn Vulkan GPU — Persistent `--mcp` Daemon):** Build từ `vendor/demucs-rs` (`main`) ra `vendor/demucs_rs/demucs.exe` hỗ trợ `--mcp` JSON-RPC (`DemucsRsDaemon` giữ sẵn Vulkan shader pipelines + model `htdemucs` trong bộ nhớ để bỏ ~60s khởi tạo từ lần 2 / chunk 2, tự nhả ~1.4 GB VRAM trước WhisperX hoặc khi tắt server), chạy `-s vocals` + streaming NumPy xuất `vocals.wav` & `no_vocals.wav = raw - vocals` chuẩn `PCM_16` (0-sample drift, `vocals corr = 0.9953`), tự fallback về `demucs_py` nếu gặp lỗi.
  - Tự động kích hoạt **Chunked Demucs** (`chunk_sec: 600`, `chunk_overlap_sec: 2.0`) cho video dài > 10 phút trên cả 2 engine: giữ RAM ~2 GB trên máy 16 GB RAM, lưu checkpoint từng chunk, hỗ trợ `cancel_event`, và ghép streaming crossfade tuyến tính (0-sample drift).
- **Stage 2 (`src/stage2_transcribe.py` & `src/stage2_tinyasr.py`):** Hỗ trợ dual-engine qua `asr_engine` (`"tinyasr"` mặc định | `"whisperx"` | `"auto"`):
  - **TinyASR (`asr_engine: "tinyasr"`, mặc định):** Gọi native Rust CLI `tools/tinyasr_cli/target/release/tinyasr_cli.exe` (0 dependency, thuần CPU SIMD INT4, **0 MB VRAM**, streaming sliding-window ~2–3 MB audio RAM, `beam=4`, `--threads` tôn trọng trần `max_cpu_percent: 80`, hỗ trợ `cancel_event` & context biasing từ tên video). Tự động giải nén từ `vendor/tinyasr/models/` hoặc tải on-demand từ HuggingFace/GitHub vào `vendor/tinyasr_models/`. Xuất word-level timestamps kèm dấu câu đổ thẳng vào `smart_segment_words()` (full 8p53s chỉ tốn **27.81s**, `RTF = 0.052`, 116 segments).
  - **WhisperX (`asr_engine: "whisperx"`):** Giữ nguyên toàn bộ pipeline WhisperX `medium` trên `cuda` (`compute_type="int8"`), tự động giới hạn `batch_size <= 2` cho GPU `<= 4.5 GB` VRAM (chống WDDM swap sang RAM), `TORCH_FORCE_NO_WEIGHTS_ONLY_LOAD=1`.
- **Stage 3 (`src/stage3_translate.py` & `src/stage3_auto_agy.py`):** Hỗ trợ cả dịch thủ công qua Antigravity lẫn chạy tự động bằng `agy.EXE` song song `3` luồng (`--effort low --disable-slash-commands --output-format text`), tự trích xuất JSON, kiểm duyệt Pydantic và tự retry tối đa `2` lần nếu lỗi schema cho cả Pass 1 & Pass 2. Prompt bắt buộc **đồng nhất 100% nội dung giữa `vi_text` và `tts_text`**, `syllables_per_sec: 4.8`, và khoảng mục tiêu **`min_target_syllables` (`80%`) – `max_syllables` (`100%`)** để tránh dịch quá cụt gây hụt giọng.
- **Stage 4 (`src/stage4_tts.py`):** Dùng **`zeroweight-ai/ZeroTTS` 0.3.0** (`vendor/ZeroTTS`, 48kHz 100% offline):
  - **Chế độ GPU PyTorch (`device: "auto" | "cuda"`, `model.safetensors`):** Hỗ trợ **`synthesize_batch` ("Many texts at once")** với mặc định `batch_size: 8` tối ưu cho GTX 1050 Ti 4 GB VRAM (chạy khi `cfg_scale <= 1.0`), tự dọn CUDA cache trước/sau Stage 4, và tự động fallback theo bậc **`8 → 4 → 2 → 1 → CPU ONNX`** nếu gặp CUDA OOM hoặc lỗi khởi tạo GPU.
  - **Chế độ CPU ONNX (`device: "cpu"`):** Giữ nguyên cơ chế giới hạn luồng `intra_op_num_threads` theo `max_cpu_percent`.
  - Tích hợp **`zerotts.normalize_vi_text()`**, 8 giọng tích hợp (Nam: `quangminh`, `huuduc`, `giahuy`, `tiendat`; Nữ: `maichi`, `baotrang`, `hamy`, `kimoanh`), cắt khoảng lặng `pydub`, lưu cache content-hash + `device`/`batch_size`/`normalized_text` trong `tts_raw/tts_manifest.json`.
- **Giới hạn CPU (`max_cpu_percent: 80`, `low_priority: true`):** Khóa cứng affinity ở cấp Windows Kernel (`SetProcessAffinityMask = 0b111` → 3/4 luồng = tối đa 75% CPU), hạ ưu tiên `BELOW_NORMAL_PRIORITY_CLASS`, truyền `intra_op_num_threads=3` cho ZeroTTS và `-threads 3` cho FFmpeg để máy không giật lag khi chạy nền.
- **Stage 5 (`src/stage5_sync.py`):** Gap Borrowing + song song hóa `pyrubberband` / FFmpeg `atempo` (`ThreadPoolExecutor` tôn trọng giới hạn CPU 80%) + **Gentle Slowdown** (`min_normal_speed: 0.85` khi `d_tts / d_orig < 0.90`) + cân bằng điểm đặt (`max_center_shift_sec: 0.25`) + **tự động đồng bộ `vi.srt`** theo `[actual_start, actual_end]` + ghép `synced_vi_vocals.wav` bằng **NumPy in-place mixing** (rút thời gian từ **~91s xuống 3.24s–7.26s**; trên full demo 113 câu nâng tỷ lệ khớp chuẩn `[0.85–1.15]` từ **6.2% → 99.1%**, `0/113` câu hụt `< 0.80`, dead air cuối câu **1.37s → 0.11s**).
- **Stage 6 (`src/stage6_mux.py`):** `loudnorm -14.0 LUFS` + `sidechaincompress` Auto-Ducking + `alimiter=limit=0.95` + mux `-c:v copy` + AAC `192k` (`vie`) + soft-sub `vi.srt` (`mov_text`, `vie`).
- **Web Studio (`web/app.py`, `web/job_manager.py`, `frontend/`):**
  - Hàng đợi **1 job hoạt động tại 1 thời điểm** (an toàn VRAM 4 GB), hỗ trợ Hủy (Cancel) & Chạy lại từ Stage bất kỳ (Resumable).
  - Live log realtime qua SSE (`/api/jobs/{id}/events`), upload streaming (`/api/upload`), phát video HTTP Range (`/api/projects/{slug}/video`), phụ đề WebVTT/SRT (`/api/projects/{slug}/subtitle/{lang}`), lịch sử dự án `workspace/` (`/api/projects`).
  - Hỗ trợ tùy chọn **Engine Tách giọng Stage 1 (`demucs_py` / `demucs_rs`)**, **Engine Nhận diện giọng nói Stage 2 (`tinyasr` / `whisperx`)**, **Thiết bị ZeroTTS (`auto`/`cuda`/`cpu`)** và **Batch size GPU (`1/2/4/8/16`)** ngay trên `UploadConfigCard` (`/api/config` + `JobCreateRequest`). Tự động gọi `shutdown_demucs_rs_daemon()` trước WhisperX CUDA để bảo vệ VRAM 4 GB.
  - Khởi động 1-click: `start_web.bat` (mặc định cổng `8001` trong worktree, đổi được qua biến `PORT`, tự dọn tiến trình cũ và mở trình duyệt) | Dừng hẳn: `Ctrl+C` hoặc `stop_web.bat`.

---

## 4. Thành phẩm đã Kiểm chứng trong `workspace/`
1. **Full Video Demo (`workspace/the_home_repo_the_effortless_multi_repo_agent_setup/`):**
   - `video_vidub.mp4`: `88.47 MB`, `533.30s` (`1920x1080` H.264 + AAC 44.1kHz stereo `vie` giọng `quangminh` + soft-sub `vi.srt`).
   - `source.srt`, `vi.srt`, `translated_vi.json`, `sync_report.json` (113/113 segments `1.00x`).
2. **Clip Test 30s (`workspace/test_clip_30s/`):**
   - `video_vidub.mp4`: `7.59 MB`, `30.50s` (8/8 segments, đã kiểm thử cả Pass 2 Overflow Retry & `auto-translate` bằng `agy.EXE`).

---

## 5. Lệnh Sử dụng Nhanh (Windows PowerShell)
```powershell
# Mở Web Studio 1-Click Auto trên worktree (mặc định http://127.0.0.1:8001)
.\start_web

# Dừng hẳn Web Studio trên cổng 8001
.\stop_web

# Chạy Stage 1 CLI bằng Demucs PyTorch (mặc định, nhanh nhất trên CUDA) hoặc Demucs-RS (Vulkan --mcp daemon)
.\.venv\Scripts\python.exe main.py separate -v "video_demo/I made a FREE alternative to ElevenLabs (Google Antigravity).mp4" --separate-engine demucs_rs --force

# Chạy Stage 2 CLI bằng TinyASR (mặc định, 0 VRAM) hoặc WhisperX (GPU CUDA)
.\.venv\Scripts\python.exe main.py transcribe -v the_home_repo_the_effortless_multi_repo_agent_setup --asr-engine tinyasr --force

# Build lại native CLI TinyASR (tối ưu SIMD CPU cục bộ)
$env:RUSTFLAGS="-C target-cpu=native"; cargo build --release --manifest-path tools\tinyasr_cli\Cargo.toml

# Chạy Stage 4 CLI bằng GPU PyTorch + synthesize_batch
.\.venv\Scripts\python.exe main.py tts -v test_clip_30s --tts-device cuda --tts-batch-size 8 --force

# Cập nhật ZeroTTS mới nhất từ GitHub
git -C vendor\ZeroTTS pull

# Tạo git worktree mới & setup tự động (copy độc lập vendor/, tạo .venv bằng uv hardlink D:\.uv-cache)
.\setup_worktree.ps1 -Branch feat/my-feature
# Hoặc chỉ định rõ đường dẫn & nhánh gốc:
.\setup_worktree.ps1 -Branch feat/ten-feature -WorktreePath D:\long_tieng-ten-feature -BaseRef feat/demucs-rs

# Kiểm tra môi trường CLI
.\.venv\Scripts\python.exe main.py check-env
```
