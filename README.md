# Auto-ViDub Pipeline & Web Studio

Hệ thống tự động hóa hoàn toàn quy trình **lồng tiếng Việt cho video** (100% thư viện mã nguồn mở miễn phí, **Zero Paid API**):

**Video gốc** $\rightarrow$ **Tách giọng & Nhạc nền** (`Demucs` GPU) $\rightarrow$ **Speech-to-Text & Timestamp mili-giây** (`WhisperX` GPU) $\rightarrow$ **Dịch ngữ cảnh & Căn âm tiết tự động** (`agy.EXE` / Google Gemini) $\rightarrow$ **Giọng đọc Tiếng Việt 100% Offline** (`ZeroTTS` 48kHz) $\rightarrow$ **Khớp nhịp Gap Borrowing** $\rightarrow$ **Hòa âm Auto-Ducking & Xuất MP4** (`FFmpeg -c:v copy` + soft-sub `vi.srt`).

---

## Tính năng nổi bật

- **Web Studio 1-Click Auto:** Giao diện web cục bộ (FastAPI + React/Vite/Tailwind) cho phép kéo-thả video, chọn giọng đọc, xem tiến trình 6 Stage + Live Log (SSE), xem trước & tải `video_vidub.mp4` + `vi.srt` ngay trên trình duyệt.
- **Tối ưu GPU 4 GB VRAM (GTX 1050 Ti):** Chống tràn VRAM cho Demucs (`--segment 5` với fallback `5 → 4 → 3 → CPU`) và WhisperX (`cuda int8`, `batch_size <= 2`, chống Windows WDDM thrashing), kèm hàng đợi chạy 1 video/lần.
- **Dịch thuật tự động không cần API trả phí:** Tự động gọi `agy.EXE` chạy song song 3 luồng cho Pass 1 (dịch batch) & Pass 2 (rút gọn câu tràn giờ), kiểm duyệt chặt bằng Pydantic.
- **ZeroTTS Offline 48kHz (`zeroweight-ai/ZeroTTS`):** Chạy 100% trên máy không lo rate-limit, tích hợp sẵn **8 giọng Việt**:
  - **Nam:** `quangminh` (mặc định), `huuduc`, `giahuy`, `tiendat`
  - **Nữ:** `maichi`, `baotrang`, `hamy`, `kimoanh`
- **Resumable Checkpoints:** Lưu đầy đủ checkpoint từng stage vào `workspace/<video_slug>/`; dễ dàng chạy lại từ bất kỳ stage nào (ví dụ chỉ đổi giọng đọc từ Stage 4 mà không phải tách giọng/nhận diện lại).

---

## Yêu cầu Hệ thống

- **OS:** Windows 10/11
- **Python:** `3.12+`
- **FFmpeg & FFprobe:** Đã thêm vào `PATH`
- **Antigravity CLI:** `agy.EXE` trên `PATH` (cho chế độ dịch tự động Stage 3)
- **Node.js:** `20+` (chỉ cần nếu muốn chỉnh sửa & build lại `frontend/`)
- **GPU (tùy chọn):** NVIDIA CUDA (đã tối ưu cho GTX 1050 Ti 4 GB VRAM với `torch==2.6.0+cu124`; tự động fallback sang CPU nếu không có GPU)

---

## Cài đặt Nhanh (Windows PowerShell)

```powershell
# 1. Tạo và kích hoạt môi trường ảo
python -m venv .venv

# 2. Cài PyTorch CUDA 12.4 (hỗ trợ GTX 1050 Ti sm_61 & các GPU NVIDIA mới hơn)
.\.venv\Scripts\python.exe -m pip install torch==2.6.0 torchaudio==2.6.0 torchvision==0.21.0 --index-url https://download.pytorch.org/whl/cu124

# 3. Cài các thư viện pipeline & web backend
.\.venv\Scripts\python.exe -m pip install -r requirements.txt

# 4. Tạo file cấu hình môi trường
Copy-Item .env.example .env

# 5. (Nếu chỉnh sửa giao diện) Build Frontend React -> frontend/dist/
cd frontend; npm install; npm run build; cd ..

# 6. Kiểm tra môi trường
.\.venv\Scripts\python.exe main.py check-env
```

---

## Cách Sử dụng

### Cách 1: Giao diện Web Studio (Khuyên dùng)
Nhấp đúp vào **[start_web.bat](start_web.bat)** hoặc chạy trong PowerShell:
```powershell
.\start_web
```
Trình duyệt sẽ tự mở tại **`http://127.0.0.1:8000`**.  
Để dừng hẳn server: nhấn **`Ctrl+C`** hoặc nhấp đúp **[stop_web.bat](stop_web.bat)** (`.\stop_web`).

### Cách 2: Chạy từng Stage qua CLI
```powershell
# Stage 1: Tách giọng & nhạc nền (thêm --skip-separate nếu muốn bỏ qua Demucs)
.\.venv\Scripts\python.exe main.py separate --video "video_demo/your_video.mp4"

# Stage 2: Nhận diện & căn timestamp -> source.json, source.srt
.\.venv\Scripts\python.exe main.py transcribe --video "video_demo/your_video.mp4"

# Stage 3: Chia batch -> Tự động dịch bằng agy.EXE -> Validate -> Gộp vi.srt
.\.venv\Scripts\python.exe main.py prepare-translate --video <slug> --batch-size 25
.\.venv\Scripts\python.exe main.py auto-translate --video <slug>
.\.venv\Scripts\python.exe main.py validate-translate --video <slug>
.\.venv\Scripts\python.exe main.py merge-translate --video <slug>

# Stage 4: Tạo giọng đọc tiếng Việt bằng ZeroTTS (offline)
.\.venv\Scripts\python.exe main.py tts --video <slug> --voice quangminh

# Stage 5: Khớp nhịp (Gap Borrowing + Time-Stretching)
.\.venv\Scripts\python.exe main.py sync --video <slug>

# Stage 6: Hòa âm Auto-Ducking & Xuất video_vidub.mp4 (-c:v copy + soft-sub)
.\.venv\Scripts\python.exe main.py mux --video "video_demo/your_video.mp4"
```

---

## Tài liệu Chi tiết
- Đặc tả kỹ thuật v3.0: [PRD_Auto_ViDub_Pipeline.md](PRD_Auto_ViDub_Pipeline.md)
- Trạng thái & kết quả kiểm thử thực tế: [PROJECT_STATE.md](PROJECT_STATE.md)
- Checklist triển khai: [todo.md](todo.md)
