# Auto-ViDub Pipeline & Web Studio

Hệ thống tự động hóa hoàn toàn quy trình **lồng tiếng Việt cho video** (100% thư viện mã nguồn mở miễn phí, **Zero Paid API**):

**Video gốc** $\rightarrow$ **Tách giọng & Nhạc nền** (`Demucs` GPU) $\rightarrow$ **Speech-to-Text & Timestamp mili-giây** (`TinyASR` Rust SIMD CPU mặc định / `WhisperX` GPU) $\rightarrow$ **Dịch ngữ cảnh & Căn âm tiết tự động** (`agy.EXE` / Google Gemini) $\rightarrow$ **Giọng đọc Tiếng Việt 100% Offline** (`ZeroTTS` 48kHz) $\rightarrow$ **Khớp nhịp Gap Borrowing** $\rightarrow$ **Hòa âm Auto-Ducking & Xuất MP4** (`FFmpeg -c:v copy` + soft-sub `vi.srt`).

---

## Tính năng nổi bật

- **Web Studio 1-Click Auto:** Giao diện web cục bộ (FastAPI + React/Vite/Tailwind) cho phép kéo-thả video, chọn giọng đọc, xem tiến trình 6 Stage + Live Log (SSE), xem trước & tải `video_vidub.mp4` + `vi.srt` ngay trên trình duyệt.
- **Stage 2 ASR Dual-Engine (`TinyASR` mặc định + `WhisperX`):** Tích hợp **`dkaraush/tinyasr`** (Rust SIMD INT4, ~32 MB/model, **0 MB VRAM**, streaming sliding-window) qua CLI bản địa `tools/tinyasr_cli` — nhận diện video 8p53s chỉ trong **27.8s** (`RTF = 0.052`, nhanh gấp **~4.5×** WhisperX GPU), tự động giải nén/tải model on-demand vào `vendor/tinyasr_models/`. Vẫn giữ **`whisperx`** (`medium` GPU `int8`) để chuyển đổi linh hoạt trên `config.yaml`, CLI (`--asr-engine`) và Web Studio khi cần độ chính xác tối đa cho tên riêng / thuật ngữ hiếm.
- **Stage 1 Dual-Engine (`Demucs PyTorch` mặc định + `Demucs-RS` Rust/Vulkan `--mcp` Daemon):** Hỗ trợ song song **`demucs_py`** (PyTorch CUDA `--segment 5→4→3→CPU`, nhanh gấp **~1.89×** `demucs_rs` Warm Daemon trên GTX 1050 Ti: video 3p51s trong **`55.03s`**) và **`nikhilunni/demucs-rs`** (`demucs_rs`, Rust/Burn Vulkan GPU, chế độ persistent **`--mcp` daemon** giữ sẵn shader & model giúp cắt bỏ ~60s khởi tạo từ lần 2/chunk 2: `164.43s → 104.24s`, tự nhả VRAM trước WhisperX và tự fallback về `demucs_py` nếu lỗi), cùng **Chunked Demucs tự động** (`600s/chunk`, crossfade `2s`, checkpoint từng chunk) giúp xử lý mượt video dài 1–2 tiếng mà không tràn RAM.
- **Dịch thuật tự động không cần API trả phí:** Tự động gọi `agy.EXE` chạy song song 3 luồng cho Pass 1 (dịch batch) & Pass 2 (rút gọn câu tràn giờ), kiểm duyệt chặt bằng Pydantic.
- **ZeroTTS 0.3.0 Offline 48kHz — GPU PyTorch + Batching (`zeroweight-ai/ZeroTTS`):** Chạy 100% trên máy không lo rate-limit, hỗ trợ **GPU PyTorch (`device="auto"/"cuda"`) + `synthesize_batch` ("Many texts at once", mặc định `batch_size=8`, nhanh gấp ~16× CPU trên GTX 1050 Ti)**, tự động fallback OOM (`8 → 4 → 2 → 1 → CPU ONNX`), tích hợp sẵn **8 giọng Việt**:
  - **Nam:** `quangminh` (mặc định), `huuduc`, `giahuy`, `tiendat`
  - **Nữ:** `maichi`, `baotrang`, `hamy`, `kimoanh`
- **Khớp giọng & phụ đề chuẩn xác (Stage 3 + Stage 5):** Dịch đầy đặn theo khoảng mục tiêu `80%–100%` âm tiết (`min_target_syllables`), kết hợp **Gentle Slowdown (`0.85×`)**, cân bằng điểm đặt và tự động đồng bộ timestamp `vi.srt` — đạt **99.1%** câu khớp chuẩn thời lượng nhân vật nói (dead air cuối câu chỉ ~0.11s).
- **Stage 5 Sync siêu tốc (NumPy In-Place Mixing + Parallel Stretch):** Thay vòng lặp `pydub.overlay` bằng cộng dồn mảng NumPy cấp phát 1 lần và song song hóa `atempo` (`ThreadPoolExecutor`), rút thời gian ghép 113 segments (8p53s) từ **~91s xuống 3.24s** (~28× nhanh hơn).
- **Resumable Checkpoints:** Lưu đầy đủ checkpoint từng stage vào `workspace/<video_slug>/`; dễ dàng chạy lại từ bất kỳ stage nào (ví dụ chỉ đổi giọng đọc từ Stage 4 mà không phải tách giọng/nhận diện lại).

---

## Yêu cầu Hệ thống

- **OS:** Windows 10/11
- **Python:** `3.12+`
- **FFmpeg & FFprobe:** Đã thêm vào `PATH`
- **Antigravity CLI:** `agy.EXE` trên `PATH` (cho chế độ dịch tự động Stage 3)
- **Rust / Cargo:** `1.85+` (edition 2024, chỉ cần 1 lần để biên dịch `tools/tinyasr_cli` cho Stage 2 `tinyasr`)
- **Node.js:** `20+` (chỉ cần nếu muốn chỉnh sửa & build lại `frontend/`)
- **GPU (tùy chọn):** NVIDIA CUDA (đã tối ưu cho GTX 1050 Ti 4 GB VRAM với `torch==2.6.0+cu124`; tự động fallback sang CPU nếu không có GPU)

---

## Cài đặt Nhanh (Windows PowerShell)

**Cách nhanh nhất (1 lệnh tự động từ A → Z — hỗ trợ tạo git worktree mới, copy độc lập `vendor/`, dùng `uv` hardlink cache `D:\.uv-cache` siêu tốc cho `.venv`, build `tinyasr_cli` & `frontend/`):**
```powershell
# Setup trong worktree hiện tại
.\setup_worktree.ps1

# Hoặc tạo git worktree mới (tự đặt tại ..\long_tieng-my-feature, copy vendor/ loại trừ target/ & tạo .venv độc lập bằng uv hardlink)
.\setup_worktree.ps1 -Branch feat/my-feature

# Tạo worktree mới với đường dẫn & nhánh gốc chỉ định (ví dụ tách từ feat/demucs-rs)
.\setup_worktree.ps1 -Branch feat/ten-feature -WorktreePath D:\long_tieng-ten-feature -BaseRef feat/demucs-rs

# Tạo worktree mới cực nhanh (dùng junction .venv 0.1s khi không đổi thư viện Python)
.\setup_worktree.ps1 -Branch feat/my-feature -ShareVenv
```

**Hoặc cài thủ công từng bước:**
```powershell
# 1. Tạo và kích hoạt môi trường ảo
python -m venv .venv

# 2. Cài PyTorch CUDA 12.4 (hỗ trợ GTX 1050 Ti sm_61 & các GPU NVIDIA mới hơn)
.\.venv\Scripts\python.exe -m pip install torch==2.6.0 torchaudio==2.6.0 torchvision==0.21.0 --index-url https://download.pytorch.org/whl/cu124

# 3. Clone ZeroTTS (GPU + synthesize_batch) và TinyASR (Stage 2 Rust SIMD) vào vendor/
git clone --depth 1 https://github.com/zeroweight-ai/ZeroTTS.git vendor\ZeroTTS
git clone --depth 1 https://github.com/dkaraush/tinyasr.git vendor\tinyasr

# 4. Build native CLI cho Stage 2 TinyASR (tối ưu SIMD CPU cục bộ)
$env:RUSTFLAGS="-C target-cpu=native"; cargo build --release --manifest-path tools\tinyasr_cli\Cargo.toml

# 5. Cài các thư viện pipeline & web backend + editable zerotts[torch]
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pip install -e "vendor\ZeroTTS[torch]"
# (Đảm bảo giữ đúng torch==2.6.0+cu124 nếu whisperx ghi đè bản CPU)
.\.venv\Scripts\python.exe -m pip install torch==2.6.0+cu124 torchaudio==2.6.0+cu124 torchvision==0.21.0+cu124 sympy==1.13.1 --index-url https://download.pytorch.org/whl/cu124 --force-reinstall --no-deps

# 6. Tạo file cấu hình môi trường
Copy-Item .env.example .env

# 7. (Nếu chỉnh sửa giao diện) Build Frontend React -> frontend/dist/
cd frontend; npm install; npm run build; cd ..

# 8. Kiểm tra môi trường
.\.venv\Scripts\python.exe main.py check-env
```

---

## Cách Sử dụng

### Cách 1: Giao diện Web Studio (Khuyên dùng)
Nhấp đúp vào **[start_web.bat](start_web.bat)** hoặc chạy trong PowerShell:
```powershell
.\start_web
```
Trình duyệt sẽ tự mở tại **`http://127.0.0.1:8001`** (cổng mặc định của worktree `feat/zerotts-gpu`, có thể đổi qua biến môi trường `PORT`).  
Để dừng hẳn server: nhấn **`Ctrl+C`** hoặc nhấp đúp **[stop_web.bat](stop_web.bat)** (`.\stop_web`).

### Cách 2: Chạy từng Stage qua CLI
```powershell
# Stage 1: Tách giọng & nhạc nền (mặc định --separate-engine demucs_py, hoặc demucs_rs; thêm --skip-separate nếu muốn bỏ qua)
.\.venv\Scripts\python.exe main.py separate --video "video_demo/your_video.mp4" --separate-engine demucs_py

# Stage 2: Nhận diện & căn timestamp -> source.json, source.srt (mặc định --asr-engine tinyasr, hoặc whisperx)
.\.venv\Scripts\python.exe main.py transcribe --video "video_demo/your_video.mp4" --asr-engine tinyasr

# Stage 3: Chia batch -> Tự động dịch bằng agy.EXE -> Validate -> Gộp vi.srt
.\.venv\Scripts\python.exe main.py prepare-translate --video <slug> --batch-size 25
.\.venv\Scripts\python.exe main.py auto-translate --video <slug>
.\.venv\Scripts\python.exe main.py validate-translate --video <slug>
.\.venv\Scripts\python.exe main.py merge-translate --video <slug>

# Stage 4: Tạo giọng đọc tiếng Việt bằng ZeroTTS (GPU batch=8 hoặc --tts-device cpu)
.\.venv\Scripts\python.exe main.py tts --video <slug> --voice quangminh --tts-device auto --tts-batch-size 8

# Stage 5: Khớp nhịp (Gap Borrowing + Time-Stretching)
.\.venv\Scripts\python.exe main.py sync --video <slug>

# Stage 6: Hòa âm Auto-Ducking & Xuất video_vidub.mp4 (-c:v copy + soft-sub)
.\.venv\Scripts\python.exe main.py mux --video "video_demo/your_video.mp4"
```

---

## Tài liệu Chi tiết
- Hướng dẫn thiết lập worktree & môi trường (`setup_worktree.ps1`): [SETUP_WORKTREE.md](SETUP_WORKTREE.md)
- Hướng dẫn cấu hình môi trường (`.env` & `.env.example`): [ENV_CONFIG.md](ENV_CONFIG.md)
- Đặc tả kỹ thuật v3.3: [PRD_Auto_ViDub_Pipeline.md](PRD_Auto_ViDub_Pipeline.md)
- Đặc tả Web Studio v1.3: [PRD_Auto_ViDub_Web_Studio.md](PRD_Auto_ViDub_Web_Studio.md)
- Trạng thái & kết quả kiểm thử thực tế: [PROJECT_STATE.md](PROJECT_STATE.md)
- Checklist triển khai: [todo.md](todo.md)
