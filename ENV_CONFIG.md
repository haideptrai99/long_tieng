# Hướng dẫn Cấu hình Môi trường (`.env` & `.env.example`)

Tài liệu này mô tả mục đích, cách sử dụng và ý nghĩa chi tiết của tất cả các biến môi trường trong `.env` và `.env.example` của **Auto-ViDub Pipeline & Web Studio**.

---

## 1. Phân biệt `.env.example` và `.env`

| File | Vai trò | Theo dõi trên Git? | Cách sử dụng |
|---|---|---|---|
| [`.env.example`](.env.example) | File mẫu chuẩn chứa danh sách biến môi trường và giá trị mặc định an toàn. | **Có** (commit vào repo) | Dùng làm bản gốc tham chiếu; không điền token/khóa bí mật vào đây. |
| `.env` | File cấu hình cục bộ riêng cho máy/worktree hiện tại. | **Không** (đã khai báo trong [`.gitignore`](.gitignore)) | Tạo bằng lệnh `Copy-Item .env.example .env` (hoặc tự tạo khi chạy `.\setup_worktree.ps1`) rồi tùy chỉnh theo phần cứng máy bạn. |

---

## 2. Thứ tự ưu tiên cấu hình

Khi khởi chạy (`src/config.py -> load_config()`), cấu hình được nạp theo thứ tự ưu tiên từ **cao đến thấp**:

1. **Tham số CLI / Web Studio UI** (ví dụ: `--separate-engine`, `--asr-engine`, `--tts-device`, `--tts-batch-size`, `--voice`, `--port`).
2. **Biến môi trường hệ thống & file `.env`** (nạp qua `python-dotenv` — biến có sẵn trong shell/OS sẽ giữ nguyên nếu không ghi đè).
3. **File `config.yaml`** (hoặc file được trỏ bởi `CONFIG_PATH`).
4. **Giá trị mặc định trong code** ([`src/config.py`](src/config.py)).

> **Lưu ý:** Một biến để trống trong `.env` (ví dụ `HF_TOKEN=`) sẽ được xem là không đặt giá trị và rơi về mặc định của `config.yaml` / code.

---

## 3. Bảng tra cứu chi tiết các biến môi trường

### 3.1. Hệ thống & Đường dẫn dự án

| Biến | Mặc định | Giá trị hợp lệ | Trường tương ứng trong `config.yaml` | Mô tả |
|---|---|---|---|---|
| `PYTHONUTF8` | `1` | `1` \| `0` | *(Biến runtime Python)* | Ép Python và các tiến trình con dùng UTF-8 mặc định trên Windows (tránh lỗi tiếng Việt `cp1252`). |
| `WORKSPACE_DIR` | `workspace` | Đường dẫn tương đối hoặc tuyệt đối | `project.workspace_dir` | Thư mục gốc chứa checkpoint từng video (`workspace/<slug>/`). |
| `CONFIG_PATH` | `config.yaml` | Đường dẫn tương đối hoặc tuyệt đối | *(Đường dẫn file YAML)* | Đường dẫn file cấu hình YAML chính sẽ được `load_config()` đọc. |
| `DEMO_VIDEO_PATH` | `video_demo/The Home Repo The effortless multi-repo agent setup.mp4` | Đường dẫn file video | `project.default_video` | Video mặc định dùng khi chạy CLI không truyền `--video` hoặc khi chạy `main.py check-env`. |

### 3.2. Phần cứng & Giới hạn tài nguyên

| Biến | Mặc định | Giá trị hợp lệ | Trường tương ứng trong `config.yaml` | Mô tả |
|---|---|---|---|---|
| `DEVICE` | `auto` | `auto` \| `cuda` \| `cpu` | `hardware.device` | Chế độ phần cứng toàn cục:<br>• `auto`: Tự dùng GPU CUDA nếu có, tự fallback sang CPU khi không có GPU hoặc tràn VRAM.<br>• `cuda`: Ưu tiên GPU NVIDIA.<br>• `cpu`: Ép chạy thuần CPU (bỏ qua CUDA và `demucs_rs` Vulkan). |
| `CUDA_VISIBLE_DEVICES` | `0` | Chỉ số GPU (`0`, `1`, ...) hoặc rỗng `""` | *(Biến runtime CUDA/PyTorch)* | Chọn GPU NVIDIA mà PyTorch/CUDA nhìn thấy. Đặt rỗng (`CUDA_VISIBLE_DEVICES=`) nếu muốn ẩn hoàn toàn GPU. |
| `MAX_CPU_PERCENT` | `80` | Số nguyên `10` – `100` | `hardware.max_cpu_percent` | Giới hạn % số luồng CPU tối đa (`OMP_NUM_THREADS`, `MKL_NUM_THREADS`, Windows Process Affinity) để tránh treo/giật máy khi chạy FFmpeg, TinyASR, ZeroTTS CPU. Ví dụ CPU 4 luồng với `80` $\rightarrow$ dùng tối đa 3 luồng. |

### 3.3. Stage 1 — Tách giọng & Nhạc nền (Vocal / BGM Separation)

| Biến | Mặc định | Giá trị hợp lệ | Trường tương ứng trong `config.yaml` | Mô tả |
|---|---|---|---|---|
| `SEPARATE_ENGINE` | `demucs_py` | `demucs_py` \| `demucs_rs` \| `auto` | `stage1_separate.engine` | Chọn engine tách giọng:<br>• `demucs_py`: Demucs PyTorch (CUDA/CPU, nhanh nhất trên GTX 1050 Ti).<br>• `demucs_rs`: Rust/Burn Vulkan GPU (`vendor/demucs_rs/demucs.exe`, hỗ trợ `--mcp` daemon; tự fallback về `demucs_py` nếu lỗi hoặc `DEVICE=cpu`).<br>• `auto`: Thử `demucs_rs` trước (nếu không phải `DEVICE=cpu`), fallback sang `demucs_py`. |

### 3.4. Stage 2 — Nhận diện giọng nói (ASR)

| Biến | Mặc định | Giá trị hợp lệ | Trường tương ứng trong `config.yaml` | Mô tả |
|---|---|---|---|---|
| `ASR_ENGINE` | `tinyasr` | `tinyasr` \| `whisperx` | `stage2_transcribe.asr_engine` | Chọn engine ASR:<br>• `tinyasr`: Rust SIMD INT4 chạy thuần CPU (`tools/tinyasr_cli`), 0 MB VRAM, rất nhanh.<br>• `whisperx`: WhisperX GPU/CPU, chính xác cao hơn với tên riêng/thuật ngữ hiếm. |
| `WHISPER_MODEL` | `medium` | `tiny` \| `base` \| `small` \| `medium` \| `large-v3` | `stage2_transcribe.model_size` | Kích thước model WhisperX (chỉ dùng khi `ASR_ENGINE=whisperx`). Với GPU 4 GB VRAM (GTX 1050 Ti), nên dùng `medium` hoặc `small`. |
| `WHISPER_COMPUTE_TYPE` | `auto` | *(Ghi chú bên dưới)* | `hardware.cuda_compute_type`<br>`hardware.cpu_compute_type` | **Lưu ý:** Hiện tại `src/config.py` **chưa đọc** biến này từ `.env`; kiểu tính toán (`int8` / `float16`) đang được cấu hình trực tiếp trong `config.yaml` mục `hardware`. |
| `HF_TOKEN` | *(rỗng)* | Token HuggingFace (`hf_...`) | *(Biến runtime HuggingFace)* | Tùy chọn. Chỉ cần khi tải model có giới hạn quyền truy cập trên HuggingFace Hub hoặc bật speaker diarization trong WhisperX. Không bắt buộc cho pipeline mặc định. |

### 3.5. Stage 4 — Tổng hợp giọng tiếng Việt (ZeroTTS Offline)

| Biến | Mặc định | Giá trị hợp lệ | Trường tương ứng trong `config.yaml` | Mô tả |
|---|---|---|---|---|
| `ZEROTTS_MODEL` | `zeroweight-ai/ZeroTTS` | Repo ID HuggingFace hoặc đường dẫn cục bộ | `stage4_tts.model_id` | Model ZeroTTS 48kHz dùng để tổng hợp giọng đọc tiếng Việt offline. |
| `ZEROTTS_DEVICE` | `auto` | `auto` \| `cuda` \| `cpu` | `stage4_tts.device` | Thiết bị riêng cho Stage 4 ZeroTTS:<br>• `auto`: Ưu tiên PyTorch CUDA (có `synthesize_batch`), tự fallback ONNX CPU nếu không có GPU hoặc OOM.<br>• `cuda`: Ép chạy PyTorch GPU.<br>• `cpu`: Chạy trực tiếp ONNX CPU (`onnxruntime`), không dùng VRAM. |
| `ZEROTTS_BATCH_SIZE` | `8` | Số nguyên `1` – `64` | `stage4_tts.batch_size` | Số câu tổng hợp song song mỗi batch trên GPU (`synthesize_batch`). Trên GTX 1050 Ti 4 GB VRAM, `8` là mức an toàn (tự hạ `8 → 4 → 2 → 1 → CPU` nếu OOM). Bị bỏ qua khi chạy CPU. |
| `ZEROTTS_VOICE` | `quangminh` | **Nam:** `quangminh`, `huuduc`, `giahuy`, `tiendat`<br>**Nữ:** `maichi`, `baotrang`, `hamy`, `kimoanh` | `stage4_tts.voice` | Giọng đọc tiếng Việt mặc định của ZeroTTS. |

### 3.6. Biến môi trường bổ sung cho Web Studio (`start_web.bat`)

| Biến | Mặc định | Mô tả |
|---|---|---|
| `PORT` | `8001` (trong `start_web.bat`) / `8000` (trong `config.yaml`) | Cổng HTTP của Web Studio khi khởi chạy qua `start_web.bat` (ví dụ: `$env:PORT=8002; .\start_web.bat`). Biến này đọc từ shell Windows trước khi gọi `main.py web --port %PORT%`. |

---

## 4. Preset cấu hình mẫu

### A. Máy có GPU NVIDIA 4 GB VRAM (ví dụ GTX 1050 Ti — Mặc định)
```dotenv
PYTHONUTF8=1
DEVICE=auto
CUDA_VISIBLE_DEVICES=0
MAX_CPU_PERCENT=80
SEPARATE_ENGINE=demucs_py
ASR_ENGINE=tinyasr
WHISPER_MODEL=medium
ZEROTTS_DEVICE=auto
ZEROTTS_BATCH_SIZE=8
ZEROTTS_VOICE=quangminh
```

### B. Máy chỉ có CPU (cài bằng `.\setup_worktree.ps1 -CpuOnly`)
```dotenv
PYTHONUTF8=1
DEVICE=cpu
CUDA_VISIBLE_DEVICES=
MAX_CPU_PERCENT=80
SEPARATE_ENGINE=demucs_py
ASR_ENGINE=tinyasr
WHISPER_MODEL=small
ZEROTTS_DEVICE=cpu
ZEROTTS_BATCH_SIZE=1
ZEROTTS_VOICE=quangminh
```

### C. Máy có GPU mạnh (8 GB+ VRAM) ưu tiên độ chính xác ASR tối đa
```dotenv
PYTHONUTF8=1
DEVICE=cuda
CUDA_VISIBLE_DEVICES=0
MAX_CPU_PERCENT=90
SEPARATE_ENGINE=demucs_py
ASR_ENGINE=whisperx
WHISPER_MODEL=large-v3
ZEROTTS_DEVICE=cuda
ZEROTTS_BATCH_SIZE=16
ZEROTTS_VOICE=quangminh
```

---

## 5. Kiểm tra cấu hình sau khi chỉnh sửa

Sau khi chỉnh `.env`, chạy lệnh sau để xác nhận cấu hình đã nạp đúng:

```powershell
.\.venv\Scripts\python.exe main.py check-env
```
