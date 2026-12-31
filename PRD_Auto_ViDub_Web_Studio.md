# Product Requirements Document (PRD): Auto-ViDub Web Studio

**Phiên bản:** 1.3 (Production-Verified Web Spec + Stage 1 Demucs/Demucs-RS Daemon Selector + TinyASR / WhisperX Selector + ZeroTTS GPU/Batch Controls)  
**Liên kết tài liệu gốc:** [PRD_Auto_ViDub_Pipeline.md](PRD_Auto_ViDub_Pipeline.md) (v3.3)  
**Môi trường vận hành:** Windows 10/11 (Localhost `http://127.0.0.1:8001` trên worktree `feat/zerotts-gpu` / `8000` trên `main`) · Python 3.12+ · Node.js 20+ · NVIDIA GTX 1050 Ti (4 GB VRAM)  
**Mục tiêu cốt lõi:** Cung cấp giao diện Web cục bộ hiện đại cho phép người dùng **kéo-thả hoặc chọn file video, tùy chỉnh giọng đọc & ngữ cảnh, rồi bấm 1 nút duy nhất** để chạy tự động toàn bộ 6 stage của Auto-ViDub Pipeline cho đến khi xuất ra `video_vidub.mp4` + `vi.srt` — hoàn toàn **0 API trả phí** nhờ `agy.EXE` và **ZeroTTS Offline**.

---

## 1. Mục tiêu & Nguyên tắc Thiết kế (Product Goals & Constraints)

1. **1-Click Full-Auto Experience:** Người dùng không cần mở terminal gõ từng lệnh Stage 1 → Stage 6 hay copy/paste JSON thủ công ở Stage 3.
2. **Single-Command Startup:** Frontend React được build sẵn ra file tĩnh (`frontend/dist/`) để FastAPI phục vụ trực tiếp. Người dùng chỉ cần nhấp đúp `start_web.bat` (hoặc gõ `.\start_web`) là mở ngay Web Studio mà không phải chạy 2 server song song.
3. **Zero Paid API:** Giai đoạn dịch thuật (Stage 3 Pass 1 & Pass 2) chạy tự động qua `agy.EXE` cục bộ; giai đoạn lồng tiếng (Stage 4) chạy 100% offline qua `zeroweight-ai/ZeroTTS`.
4. **Hardware-Safe for 4 GB VRAM:** Bắt buộc dùng **Hàng đợi 1 job hoạt động tại 1 thời điểm (Single-Active-Job Queue)** để tránh xung đột VRAM giữa Demucs GPU và WhisperX GPU trên card 4 GB VRAM (GTX 1050 Ti).
5. **Resumable & Transparent:** Hiển thị trực tiếp trạng thái từng Stage, thời gian xử lý, và **Live Logs thời gian thực (SSE)**; hỗ trợ **Hủy (Cancel)** và **Chạy lại từ Stage bất kỳ** tận dụng checkpoint sẵn có trong `workspace/`.

---

## 2. Kiến trúc Hệ thống & Tech Stack

| Lớp (Layer) | Công nghệ | Vai trò |
| :--- | :--- | :--- |
| **Frontend SPA** | **React 19**, **Vite 6**, **TypeScript**, **Tailwind CSS v4**, `lucide-react` | Giao diện Dark-Mode Studio trực quan, responsive, build tĩnh ra `frontend/dist/`. |
| **Backend API** | **FastAPI**, **Uvicorn**, `python-multipart` | REST API, Server-Sent Events (SSE), streaming upload, HTTP Range video streaming, serve SPA tĩnh. |
| **Job Orchestrator** | `web/job_manager.py` (`threading` + `queue.Queue` + `asyncio`) | Hàng đợi 1 job/lần, điều phối Stage 1 → 6 + tự động vòng lặp Overflow Retry (≤ 2 vòng), bắt `stdout/stderr` đẩy vào SSE. |
| **Stage 3 Auto Engine** | `src/stage3_auto_agy.py` (`subprocess` + `ThreadPoolExecutor`) | Gọi `agy.EXE -p ... --effort low --disable-slash-commands --output-format text` song song 3 luồng + Pydantic validator + auto-retry. |
| **Windows Launchers** | `start_web.bat`, `stop_web.bat`, `main.py web` | Khởi động 1-click (mặc định cổng `8001` trong worktree `feat/zerotts-gpu`, hỗ trợ đổi `PORT`, tự dọn tiến trình cũ & tự mở trình duyệt) và dừng hẳn server. |

```mermaid
flowchart LR
    User["Trình duyệt Web\nhttp://127.0.0.1:8000"]
    SPA["React + Vite + Tailwind SPA\n(frontend/dist/)"]
    API["FastAPI Backend\n(web/app.py)"]
    QM["Single-Active-Job Queue\n(web/job_manager.py)"]
    Pipe["Auto-ViDub Pipeline\nStage 1→2 (GPU) · Stage 3 (3x agy.EXE)\nStage 4→5 (ZeroTTS + Sync) · Stage 6 (Mux)"]

    User <--> SPA
    SPA <-->|"REST API + SSE Live Logs\n+ HTTP Range Video"| API
    API --> QM
    QM -->|"1 video / lần"| Pipe
    Pipe -->|"Checkpoints + video_vidub.mp4"| API
```

---

## 3. Đặc tả Chức năng & Giao diện (Functional & UI Requirements)

### 3.1. Thanh Tiêu đề & Trạng thái Phần cứng (Header Bar)
* Hiển thị tên ứng dụng **Auto-ViDub Web Studio** và mô tả pipeline.
* Tự động đọc từ `/api/config` và hiển thị 3 badge trạng thái thời gian thực:
  * **GPU:** Tên card & dung lượng VRAM (ví dụ: `NVIDIA GeForce GTX 1050 Ti (4.0 GB VRAM)` hoặc `CPU Fallback`).
  * **Antigravity CLI:** `agy.EXE: Sẵn sàng` / `Thiếu`.
  * **TTS Engine:** `ZeroTTS Offline`.

### 3.2. Module 1: Chọn Video & Cấu hình (`UploadConfigCard`)
* **Kéo-thả / Upload Video:** Hỗ trợ `.mp4`, `.mkv`, `.mov`, `.webm`, `.avi` kèm thanh tiến trình upload `%` (`XMLHttpRequest.upload.onprogress`), lưu streaming theo từng chunk 1 MB vào `workspace/_uploads/` để không ngốn RAM với file video lớn.
* **Chọn nhanh video có sẵn:** Dropdown liệt kê tự động các file trong `video_demo/`, `workspace/_uploads/`, và `workspace/_test_clip_30s.mp4` kèm dung lượng (MB).
* **Chọn Engine Tách giọng & Nhạc nền (Stage 1 — `separate_engine`):**
  * `Demucs PyTorch (Mặc định · GPU CUDA nhanh gấp ~1.89× Warm Daemon trên GTX 1050 Ti)`.
  * `Demucs-RS (Rust · Burn Vulkan GPU, chế độ --mcp daemon giữ sẵn shader/model, tự nhả VRAM trước WhisperX, tự fallback)` — hiển thị trạng thái `environment.demucs_rs_ready` và tự disable khi bật bỏ qua tách giọng.
* **Chọn Engine Nhận diện giọng nói (Stage 2 ASR — `asr_engine`):**
  * `TinyASR (Mặc định · Siêu nhanh CPU SIMD, 0 VRAM)` — tự động kiểm tra trạng thái `environment.tinyasr_ready`.
  * `WhisperX <model_size> (GPU CUDA · Chính xác cao cho thuật ngữ chuyên ngành)`.
* **Chọn giọng đọc ZeroTTS (8 giọng cục bộ 48kHz):**
  * Nam: `quangminh`, `huuduc`, `giahuy`, `tiendat`.
  * Nữ: `maichi`, `baotrang`, `hamy`, `kimoanh`.
* **Cấu hình tăng tốc ZeroTTS (Stage 4):**
  * **Thiết bị ZeroTTS (`tts_device`):** `Auto (Ưu tiên GPU, tự fallback CPU)` / `GPU (PyTorch CUDA)` / `CPU (ONNX Runtime)`.
  * **Batch size GPU (`tts_batch_size`):** `1 / 2 / 4 / 8 (Khuyến nghị GTX 1050 Ti 4 GB) / 16` cho `synthesize_batch` (tự động disable khi chọn `CPU`).
* **Chế độ Resumable (`Chạy từ Stage`):** Chọn bắt đầu từ Stage `1` đến `6` (ví dụ chọn Stage `4` để đổi giọng đọc và giữ nguyên kết quả tách giọng + dịch thuật đã làm).
* **Tùy chọn nhanh (Toggles):**
  * Tách giọng & giữ nhạc nền (`Demucs GPU` — tắt tương đương `--skip-separate`).
  * Nhúng soft-sub Tiếng Việt (`vi.srt`).
  * Ghi đè toàn bộ checkpoint (`--force`).
* **Ngữ cảnh dịch thuật mở rộng (Collapsible):**
  * `Domain` (Chủ đề video).
  * `Tone` (Giọng văn / cách xưng hô).
  * `Glossary` (Bảng từ điển thuật ngữ `key → value`, cho phép thêm/xóa dòng linh hoạt).
* **Nút CTA chính:** `Bắt đầu Lồng tiếng Auto (Stage 1 → 6)`.

### 3.3. Module 2: Giám sát Pipeline Realtime (`PipelineMonitor`)
* Hiển thị thông tin job hiện tại: tên video, giọng đọc, Job ID, badge trạng thái (`Đang chờ hàng đợi | Đang xử lý... | Hoàn thành | Gặp lỗi | Đã hủy`).
* **6-Stage Stepper:** 6 thẻ trực quan cho Stage 1 → Stage 6, hiển thị icon trạng thái (`pending`, `running` spinner, `done`, `skipped`, `error`, `cancelled`), thời gian xử lý từng stage (giây), và ghi chú chi tiết (vd: `0 overflow` hoặc `Vòng rút gọn #1`).
* **Nút Hủy tiến trình (`Cancel`):** Hủy an toàn job đang chờ hoặc đang chạy (ngắt subprocess `agy.EXE` và dừng giữa các bước).
* **Khung Live Logs (SSE):** Nhận và hiển thị log thời gian thực theo từng dòng kèm timestamp `[HH:MM:SS]`, tự động cuộn xuống dòng mới nhất.

### 3.4. Module 3: Xem trước & Tải Thành phẩm (`ResultViewer`)
* Tự động hiện ra ngay khi job hoàn thành (hoặc khi người dùng bấm chọn một dự án đã xong trong Lịch sử).
* **Trình phát HTML5 `<video controls>`:** Hỗ trợ tua mượt bằng HTTP `206 Partial Content` (Range streaming) và tự động nạp track phụ đề tiếng Việt (`WebVTT` chuyển đổi động từ `vi.srt`).
* **Nút tải nhanh 1-click:**
  * `Tải video_vidub.mp4` (`?download=true`).
  * `Tải vi.srt` (Phụ đề Tiếng Việt).
  * `source.srt` (Phụ đề gốc Tiếng Anh).

### 3.5. Module 4: Lịch sử Dự án (`ProjectHistory`)
* Cột bên phải tự động quét toàn bộ thư mục con trong `workspace/` (bỏ qua thư mục `_uploads`).
* Hiển thị từng dự án kèm:
  * Tên `slug` và biểu tượng Play nếu đã có `video_vidub.mp4`.
  * **6 huy hiệu checkpoint `S1✓` → `S6✓`** giúp biết ngay dự án đã chạy tới bước nào.
  * Dung lượng file đầu ra (MB) và thời gian cập nhật gần nhất.
* Bấm vào bất kỳ dự án nào để mở xem lại ngay trong `ResultViewer`.

---

## 4. Đặc tả API Backend (`web/app.py`)

| Method | Endpoint | Mô tả | Response chính |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/config` | Lấy danh sách giọng ZeroTTS, cấu hình mặc định & trạng thái phần cứng | `{ voices, defaults, environment }` |
| `GET` | `/api/demo-videos` | Liệt kê video có sẵn trong `video_demo/` và `workspace/_uploads/` | `DemoVideoItem[]` |
| `GET` | `/api/projects` | Quét `workspace/` trả về danh sách project & trạng thái checkpoint `S1..S6` | `ProjectItem[]` |
| `POST` | `/api/upload` | Streaming upload file video (`multipart/form-data`, chunk 1 MB) | `{ name, path, slug, size_mb }` |
| `POST` | `/api/jobs` | Tạo & đưa job lồng tiếng vào hàng đợi (`JobCreateRequest`) | `JobRecord` |
| `GET` | `/api/jobs` | Danh sách các job gần nhất (mới nhất trước) | `JobRecord[]` |
| `GET` | `/api/jobs/{job_id}` | Chi tiết trạng thái + logs của 1 job | `JobRecord` |
| `POST` | `/api/jobs/{job_id}/cancel` | Gửi tín hiệu hủy job đang chờ hoặc đang chạy | `{ cancelled: true, job_id }` |
| `GET` | `/api/jobs/{job_id}/events` | Stream SSE (`text/event-stream`): gửi `snapshot`, `status`, `log`, keepalive | SSE Events |
| `GET` | `/api/projects/{slug}/video` | Stream `video_vidub.mp4` hỗ trợ HTTP Range (`?download=true` để tải về) | `video/mp4` (`200`/`206`) |
| `GET` | `/api/projects/{slug}/subtitle/{lang}` | Trả phụ đề `vi` hoặc `en` (`?format=srt` để tải, `?format=vtt` cho `<track>`) | `text/vtt` / `application/x-subrip` |

---

## 5. Yêu cầu Phi chức năng & Vận hành (NFRs)

* **Quản lý tiến trình trên Windows:**
  * `start_web.bat` tự kiểm tra `Get-NetTCPConnection` trên cổng `%PORT%` (mặc định `8001` trong worktree `feat/zerotts-gpu`, cho phép ghi đè qua biến môi trường `PORT`) và dừng tiến trình cũ trước khi khởi chạy server mới, tránh xung đột với cổng `8000` của `main`.
  * `stop_web.bat` dừng sạch tiến trình server đang giữ cổng `%PORT%` (hoặc cổng truyền qua tham số đầu tiên) chỉ với 1 lần nhấp đúp.
* **An toàn bộ nhớ:** Upload ghi thẳng ra đĩa theo từng chunk 1 MB; danh sách log trong RAM giới hạn tối đa 1000 dòng/job.
* **Tự phục hồi lỗi Stage 3:** Nếu `agy.EXE` trả về JSON sai schema hoặc thiếu ID, `stage3_auto_agy.py` tự động gửi kèm danh sách lỗi Pydantic để `agy.EXE` sửa lại (tối đa 2 lần retry/batch).

---

## 6. Cấu trúc Thư mục Web Studio

```text
long_tieng/
├── start_web.bat                      # Khởi động Web Studio 1-click + tự mở trình duyệt
├── stop_web.bat                       # Dừng hẳn Web Studio trên cổng 8000
├── src/
│   └── stage3_auto_agy.py             # Bộ chạy tự động Stage 3 (Pass 1 & 2) bằng agy.EXE
├── web/
│   ├── __init__.py
│   ├── job_manager.py                 # Hàng đợi 1 job/lần, điều phối 6 stage, SSE broadcaster
│   └── app.py                         # FastAPI REST + SSE + Range streaming + Static SPA
└── frontend/
    ├── package.json / vite.config.ts / tsconfig.json / index.html
    ├── dist/                          # Bản build tĩnh được FastAPI serve tại "/"
    └── src/
        ├── main.tsx / index.css / App.tsx / api.ts
        └── components/
            ├── UploadConfigCard.tsx
            ├── PipelineMonitor.tsx
            ├── ResultViewer.tsx
            └── ProjectHistory.tsx
```

---

## 7. Tiêu chí Nghiệm thu (Acceptance Criteria — Đã Kiểm chứng)

- [x] `main.py auto-translate --video test_clip_30s --force` chạy thành công bằng `agy.EXE` và PASS Pydantic validation `8/8`.
- [x] `cd frontend; npm run build` (`tsc -b && vite build`) thành công không lỗi TypeScript, sinh ra `frontend/dist/`.
- [x] Truy cập `http://127.0.0.1:8000`: toàn bộ API (`/api/config`, `/api/demo-videos`, `/api/projects`, `/api/jobs`) trả HTTP `200`, 0 lỗi console.
- [x] Trình phát `<video>` tải mượt `video_vidub.mp4` (`206 Partial Content`) kèm phụ đề tiếng Việt WebVTT và nút tải file hoạt động chính xác.
- [x] `start_web.bat` & `stop_web.bat` khởi động và dừng sạch server trên cổng cấu hình (`8001` trên worktree `feat/zerotts-gpu`, chuẩn CRLF) trên Windows.
- [x] `GET /api/config` trả về `defaults.tts_device = "auto"`, `defaults.tts_batch_size = 8`; `JobCreateRequest` và `UploadConfigCard` truyền chuẩn xuống Stage 4 GPU/Batch.
- [x] Stage 5 tối ưu bằng NumPy in-place mixing + `ThreadPoolExecutor` rút ngắn thời gian bước Sync trên Web Studio từ **~91s xuống 3.24s** (113 segments, 0 overflow).
- [x] Stage 1 hỗ trợ **Chunked Demucs** (`chunk_sec: 600`, `overlap: 2.0s`) + `cancel_event` từ Web Studio: xử lý an toàn video dài ~1.5 tiếng trên máy 16 GB RAM, có log tiến độ & checkpoint từng chunk.
- [x] Khớp giọng & phụ đề (`min_target_syllables` 80%–100% + Stage 5 Gentle Slowdown `0.85×` + tự động đồng bộ `vi.srt`): trên demo `The Home Repo` đạt **112/113 (99.1%)** khớp chuẩn `[0.85–1.15]`, `0/113` câu hụt `< 0.80`, dead air cuối câu giảm từ `1.37s → 0.11s`.
- [x] `GET /api/config` trả về `defaults.asr_engine = "tinyasr"`, `environment.tinyasr_ready = true`; `JobCreateRequest` và `UploadConfigCard` truyền chuẩn `asr_engine` (`tinyasr` | `whisperx`) + `cancel_event` xuống Stage 2.
- [x] `GET /api/config` trả về `defaults.separate_engine = "demucs_py"`, `environment.demucs_rs_ready = true`; `JobCreateRequest` và `UploadConfigCard` truyền chuẩn `separate_engine` (`demucs_py` | `demucs_rs`) xuống Stage 1, hỗ trợ `DemucsRsDaemon` (`--mcp`) + tự nhả VRAM trước WhisperX CUDA.

---

## 8. Lộ trình Mở rộng Tương lai (Backlog — v1.1+)
- **SRT Editor trực tiếp trên Web:** Thêm tùy chọn "Tạm dừng sau Stage 3" cho phép người dùng sửa nhanh câu dịch tiếng Việt trên giao diện trước khi bấm chạy tiếp Stage 4 (ZeroTTS).
- **Batch Queue đa video:** Cho phép chọn nhiều file video một lúc để tự động chạy lần lượt qua đêm.
- **Zero-Shot Voice Cloning trên Web:** Cho phép upload đoạn âm thanh mẫu 5–10 giây để ZeroTTS nhân bản giọng đọc tùy chỉnh.
- **Quản lý dung lượng Workspace:** Thêm nút xóa project cũ hoặc dọn file tạm (`raw_audio.wav`, `tts_raw/`) trực tiếp từ cột Lịch sử.
