# Product Requirements Document (PRD): Auto-ViDub Pipeline (All-in-One + Web Studio)

**Phiên bản:** 3.3 (Production-Verified Spec — GTX 1050 Ti GPU + Stage 1 Dual-Engine Demucs/Demucs-RS Daemon + TinyASR Rust SIMD + ZeroTTS 0.3.0 GPU/Batch + Web Studio)  
**Vai trò thiết kế:** Principal Architect  
**Môi trường phát triển mục tiêu:** Google Antigravity (Agentic IDE) + Windows (Python 3.12+, Rust/Cargo 1.85+, Node.js 24+, NVIDIA GTX 1050 Ti 4 GB VRAM)  
**Mục tiêu cốt lõi:** Xây dựng hệ thống tự động hóa hoàn toàn quy trình từ Video gốc $\rightarrow$ Tách nền/Giọng nói (GPU) $\rightarrow$ Tạo SRT chuẩn dấu câu & timestamp (**TinyASR** Rust SIMD CPU mặc định / **WhisperX** GPU) $\rightarrow$ Dịch thuật ngữ cảnh & căn chỉnh độ dài tự động bằng **Google Gemini / `agy.EXE`** $\rightarrow$ Lồng tiếng Việt tự nhiên 100% offline bằng **ZeroTTS** $\rightarrow$ Khớp nhịp & Hòa âm Auto-Ducking xuất `video_vidub.mp4`, hỗ trợ cả **CLI** lẫn **Web Studio 1-Click Auto** bằng 100% thư viện miễn phí.

---

## 1. Quy tắc Kiến trúc Bắt buộc (Core Architectural Rules)

Mọi code trong dự án tuân thủ 4 nguyên tắc cốt lõi:
1. **Modular & Resumable Pipeline:** Tách biệt rõ 6 stage. Mọi stage lưu checkpoint trung gian (JSON/WAV/SRT/Manifest) vào `workspace/<video_slug>/`. Nếu chạy lại, tự động skip các stage đã hoàn thành trừ khi có cờ `--force` hoặc chọn `start_from_stage`.
2. **Windows-Safe & UTF-8 First:** Dùng `pathlib.Path` cho mọi đường dẫn. Mọi thao tác đọc/ghi text, JSON, SRT bắt buộc dùng `encoding="utf-8"`. Subprocess gọi `ffmpeg`/`ffprobe`/`demucs`/`agy.EXE` bắt lỗi đầy đủ và in rõ `stderr`.
3. **Low-VRAM GPU Optimization & Hardware Fallback:**
   - Tối ưu chuyên biệt cho GPU 4 GB VRAM (như **NVIDIA GeForce GTX 1050 Ti**, kiến trúc Pascal `sm_61`) dùng `torch==2.6.0+cu124` + `PYTORCH_CUDA_ALLOC_CONF=max_split_size_mb:128`.
   - **Demucs:** Tự động giới hạn `--segment 5` (fallback giảm dần `5s → 4s → 3s → CPU`) khi gặp OOM.
   - **WhisperX:** Dùng `cuda` với `compute_type="int8"`, tự động giới hạn `batch_size <= 2` cho GPU `<= 4.5 GB` VRAM để chống tràn VRAM ngầm (Windows WDDM Shared GPU Memory thrashing); tự fallback sang CPU `int8` nếu không có CUDA.
   - **Giới hạn CPU (`max_cpu_percent: 80`, `low_priority: true`):** Khóa cứng `SetProcessAffinityMask` trên Windows (3/4 luồng trên CPU 4 nhân = trần 75% CPU), đặt `BELOW_NORMAL_PRIORITY_CLASS`, giới hạn `OMP_NUM_THREADS`, `ZeroTTS(intra_op_num_threads)` và FFmpeg `-threads` để máy không bị treo/lag khi chạy nền.
4. **Zero Paid API:** Không sử dụng bất kỳ API trả phí bên ngoài nào. Khâu dịch thuật hỗ trợ cả 2 chế độ:
   - **Chế độ tự động (1-Click Auto):** Gọi `agy.EXE -p ... --effort low` chạy song song 3 luồng (`src/stage3_auto_agy.py`) kèm Pydantic validation & auto-retry.
   - **Chế độ thủ công/Agentic:** Xuất/nhập file JSON cục bộ để Google Gemini (Helium Low) trong Antigravity trực tiếp đọc và ghi kết quả.

---

## 2. Tech Stack (100% Free Open-Source + Antigravity Native)

| Giai đoạn | Chức năng | Thư viện / Công cụ | Lý do lựa chọn |
| :--- | :--- | :--- | :--- |
| **Core Runtime** | Ngôn ngữ & Validation | **Python 3.12+**, `pydantic`, `rich`, `typer`, `PyYAML`, `python-dotenv` | Mạnh về AI/Audio, validate JSON chặt chẽ, CLI đẹp, cấu hình `.env` + `config.yaml`. |
| **Media I/O** | Tách/Ghép Audio-Video | **FFmpeg 9.x** (`ffmpeg-python`) | Xử lý cực nhanh, hỗ trợ `atempo`, `loudnorm`, `sidechaincompress`, `alimiter`. |
| **Stage 1: Separation** | Tách giọng & Nhạc nền | **`facebookresearch/demucs`** (`demucs_py` mặc định, CUDA `cu124`) / **`nikhilunni/demucs-rs`** (`demucs_rs`, Rust/Burn Vulkan GPU, persistent `--mcp` daemon) | `demucs_py` nhanh gấp ~1.89× `demucs_rs` Warm Daemon trên GTX 1050 Ti (3p51s: `55.03s` vs `104.24s`); `demucs_rs` không phụ thuộc PyTorch, giữ sẵn shader/model qua `--mcp` (bỏ ~60s init), hữu ích cho GPU Vulkan (AMD/Intel) và tự fallback về `demucs_py` nếu lỗi. |
| **Stage 2: ASR & Align** | Speech-to-Text + Dấu câu | **`dkaraush/tinyasr`** (mặc định, Rust SIMD INT4 CPU qua `tools/tinyasr_cli`, 0 MB VRAM) / **`m-bain/whisperX`** (`faster-whisper` `medium` `int8` GPU) | TinyASR nhanh gấp ~4.5× WhisperX GPU (8p53s trong **27.8s**, 0 VRAM, ~32 MB/model); giữ WhisperX khi cần độ chính xác tối đa cho thuật ngữ/tên riêng hiếm. |
| **Stage 3: Translation** | Dịch ngữ cảnh & Căn nhịp | **Google Gemini (Helium Low)** @ Antigravity / **`agy.EXE`** | Chạy tự động song song 3 luồng không cần API key, kiểm duyệt chặt bằng Pydantic. |
| **Stage 4: TTS** | Giọng đọc Tiếng Việt | **`zeroweight-ai/ZeroTTS` 0.3.0** (PyTorch GPU `model.safetensors` + `synthesize_batch`, fallback ONNX CPU, 48kHz Offline) | **100% offline cục bộ**, 0 rate-limit, 8 giọng Nam/Nữ tự nhiên, tăng tốc **~16×** bằng GPU batch trên GTX 1050 Ti, đọc tốt từ tiếng Anh xen kẽ. |
| **Stage 5: Sync Engine** | Khớp nhịp & Co giãn tốc độ | **NumPy in-place mixing** + `soundfile` + `scipy` + song song hóa **`pyrubberband`** / **FFmpeg `atempo`** (`ThreadPoolExecutor`) | Ghép 113 segments (8p53s) chỉ **3.24s** (nhanh gấp ~28× `pydub.overlay`), co giãn thời lượng giữ nguyên cao độ + Gap Borrowing. |
| **Stage 6: Mixing** | Hòa âm & Xuất Video | **FFmpeg** (`loudnorm` + `sidechaincompress` + `alimiter`) | Tự động giảm nhạc nền (Auto-Ducking) khi có thoại, mux `-c:v copy` + soft-sub `vi.srt`. |
| **Web Studio** | Giao diện 1-Click Auto | **FastAPI + Uvicorn** (SSE, Range stream) + **React 19 + Vite + Tailwind CSS v4** | Build tĩnh vào `frontend/dist/`, khởi động 1 lệnh duy nhất (`start_web.bat` / `main.py web`). |

---

## 3. Luồng Dữ liệu (Data Pipeline)

```text
[Web Studio UI (React) / CLI (main.py)]
       │  (Upload / Chọn video + Cấu hình giọng ZeroTTS & ngữ cảnh)
       ▼
[Input Video (.mp4/.mkv/.mov/.webm)]
       │
       ▼ (FFmpeg)
[Raw Audio (.wav 44.1kHz stereo)]
       │
       ▼ (Stage 1: Demucs htdemucs — GPU 4GB anti-OOM)
       ├──► [no_vocals.wav] (Nhạc nền & SFX gốc) ─────────────────────────┐
       └──► [vocals.wav] (Giọng nói gốc)                                  │
                 │                                                        │
                 ▼ (Stage 2: TinyASR Rust SIMD CPU [mặc định] / WhisperX GPU) │
       [source.json & source.srt] (Chuẩn dấu câu, timestamp ms)           │
                 │                                                        │
                 ▼ (Stage 3: Python Batching <-> 3x agy.EXE / Gemini)     │
       [translated_vi.json & vi.srt] (Khớp âm tiết, chuẩn dấu câu TTS)    │
                 │                                                        │
                 ▼ (Stage 4: ZeroTTS Offline 48kHz + Silence Trimming)    │
       [tts_raw/seg_XXXX.wav] ──(Nếu tràn giờ -> Auto Pass 2 qua agy.EXE) │
                 │                                                        │
                 ▼ (Stage 5: Sync Engine - Gap Borrowing + atempo)        │
       [synced_vi_vocals.wav] (Khớp timeline tuyệt đối với video gốc)     │
                 │                                                        │
                 ▼ (Stage 6: FFmpeg Loudnorm + Auto-Ducking & Muxing) ◄───┘
[Output Video: video_vidub.mp4] + [vi.srt] (Phát & tải trực tiếp trên Web Studio)
```

---

## 4. Đặc tả Kỹ thuật Chi tiết từng Giai đoạn

### Stage 1: Tách Vocal & Nhạc nền (`src/stage1_separate.py` & `src/stage1_demucs_rs.py`)
Hỗ trợ 2 engine chọn linh hoạt qua `stage1_separate.engine` (`"demucs_py"` mặc định | `"demucs_rs"` | `"auto"`), cờ CLI `--separate-engine`, và Web Studio:
* Trích xuất audio `raw_audio.wav` (stereo, 44.1kHz, PCM 16-bit) bằng FFmpeg.
* **Engine mặc định — `demucs_py` (PyTorch CUDA/CPU):**
  * Kiểm tra tương thích kernel CUDA (`torch.zeros(1, device="cuda")`) và dung lượng VRAM trước khi chạy.
  * Chạy `demucs --two-stems=vocals -n htdemucs --shifts 0 --overlap 0.15 -j 1 --segment <sec>` kèm `PYTORCH_CUDA_ALLOC_CONF=max_split_size_mb:128`.
  * **Chống tràn VRAM 4 GB:** Tự động thử giảm dần `--segment` (`5s → 4s → 3s`) nếu gặp CUDA OOM trước khi fallback sang CPU.
* **Engine thay thế — `demucs_rs` (`nikhilunni/demucs-rs`, Rust/Burn Vulkan GPU):**
  * Sử dụng `vendor/demucs_rs/demucs.exe` (build release từ `vendor/demucs-rs` `main` có `--mcp`, hoặc tự tải prebuilt `v0.3.4` on-demand).
  * Chạy chế độ **Persistent Daemon (`DemucsRsDaemon` qua `demucs --mcp` JSON-RPC)** để giữ sẵn Vulkan shader pipelines & weights trong bộ nhớ (tiết kiệm ~60s khởi tạo từ lần 2 / chunk 2), hỗ trợ `notifications/progress` & `notifications/cancelled`, tự động gọi `shutdown_demucs_rs_daemon()` để nhả ~1.4 GB VRAM trước WhisperX CUDA hoặc khi tắt server.
  * Tách `-s vocals` rồi dùng streaming NumPy xuất `vocals.wav` & `no_vocals.wav = clip(raw - vocals, -1, 1)` chuẩn `PCM_16` (0-sample drift, tiết kiệm 4× đĩa tạm), tự động fallback sang `demucs_py` nếu gặp lỗi Vulkan/OOM.
* **Chunked Demucs chống tràn RAM cho video dài (`chunk_sec: 600`, `chunk_overlap_sec: 2.0`):** Áp dụng cho cả 2 engine khi audio dài hơn `600s` (10 phút), lưu checkpoint từng chunk tại `_demucs_chunks/`, hỗ trợ `cancel_event` từ Web Studio, rồi ghép streaming bằng `soundfile.SoundFile` với crossfade tuyến tính 2s (0-sample drift).
* Lưu metadata `stage1_meta.json` (có trường `engine_requested`, `engine_used`) và hỗ trợ cờ `--skip-separate` (nếu bỏ qua, Stage 6 tự động hạ âm lượng track gốc xuống $-18\text{ dB}$).

### Stage 2: Tạo SRT chuẩn dấu câu & Timestamp (`src/stage2_transcribe.py` & `src/stage2_tinyasr.py`)
Hỗ trợ 2 engine chọn linh hoạt qua `stage2_transcribe.asr_engine` (`"tinyasr"` mặc định | `"whisperx"` | `"auto"`), cờ CLI `--asr-engine`, và Web Studio:
* **Engine mặc định — `tinyasr` (`src/stage2_tinyasr.py` + `tools/tinyasr_cli`):**
  * Gọi binary Rust bản địa `tools/tinyasr_cli/target/release/tinyasr_cli.exe` (0 dependency, thuần CPU SIMD INT4, **0 MB VRAM**, streaming sliding-window ~2–3 MB audio RAM, `beam=4`, `--threads` tuân thủ `max_cpu_percent: 80`, hỗ trợ `cancel_event` và context biasing từ tên video).
  * Tự động ánh xạ ngôn ngữ (`en`/`ru`/`uk` → `en-ru-uk.tzf.gz`, `vi` → `vi.tzf.gz`, `zh` → `zh.tzf.gz`, `ja` → `ja.tzf.gz`...) + `silero_vad.onnx.gz`, ưu tiên giải nén từ `vendor/tinyasr/models/` hoặc tải on-demand từ HuggingFace/GitHub vào `vendor/tinyasr_models/`.
  * FFmpeg chuyển `vocals.wav` sang PCM 16 kHz mono float32 tạm, nhận mảng word timestamps kèm dấu câu & viết hoa, sau đó xóa file tạm.
* **Engine thay thế — `whisperx` (`src/stage2_transcribe.py`):**
  * Đặt `TORCH_FORCE_NO_WEIGHTS_ONLY_LOAD=1` tương thích PyTorch 2.6 + Pyannote VAD.
  * Chạy `WhisperX` (`medium`, VAD chống hallucination) trên `cuda` với `compute_type="int8"`, tự động giới hạn `batch_size <= 2` cho GPU `<= 4.5 GB` VRAM (tránh WDDM swap sang RAM); tự fallback sang CPU `int8` nếu lỗi CUDA.
  * Giải phóng VRAM (`gc.collect()` + `torch.cuda.empty_cache()`) trước khi chạy `whisperx.align()` lấy timestamp cấp độ từ.
* **Smart Segmentation (dùng chung cho cả 2 engine):** Ưu tiên ngắt đoạn tại `.`, `?`, `!`, hoặc `,` khi khoảng lặng $> 0.4\text{s}$. Độ dài mỗi block SRT từ $1.5\text{s}$ đến $7.0\text{s}$. Xuất ra `source.json` (có trường `"engine"`) và `source.srt`.

### Stage 3: Dịch thuật & Kiểm soát Nhịp điệu (`src/stage3_translate.py` & `src/stage3_auto_agy.py`)
Tách thành **2 Pass** phối hợp giữa Python (chia batch + validate bằng Pydantic) và **Google Gemini (Helium Low) / `agy.EXE`**:

* **Thông số kỹ thuật bắt buộc:**
  * Công thức ngân sách âm tiết: $\text{max\_syllables} = \max(3, \lfloor \text{duration\_sec} \times 4.8 \rfloor)$ và sàn mục tiêu $\text{min\_target\_syllables} = \max(3, \lfloor \text{max\_syllables} \times 0.80 \rfloor)$ (`min_fill_ratio: 0.80`) để bản dịch đầy đặn trong khoảng `80%–100%`, không bị tóm tắt quá cụt gây hụt giọng.
  * Đồng nhất 100% nội dung giữa `vi_text` và `tts_text` (cấm lược bớt từ/thông tin riêng ở `tts_text`; giữ nguyên số, `%`, ngày giờ tự nhiên để Stage 4 chuẩn hóa qua `normalize_vi_text`).
  * Kích thước lô (Batch Size): `20` đến `25` segments/file (`batches/batch_001_in.json`, ...).
  * Sliding Window: Kèm `2` câu trước (`prev_context`) và `2` câu sau (`next_context`).
  * Vòng lặp rút gọn (Overflow Retry): Tối đa `2` vòng (`max_retries = 2`).
  * Chạy tự động: `agy.EXE -p <prompt> --effort low --disable-slash-commands --output-format text`, song song `3` luồng (`agy_concurrency: 3`), tự parse JSON & retry tối đa `2` lần nếu lỗi Pydantic.
* **Các lệnh CLI của Stage 3:**
  * `python main.py prepare-translate --video <slug> --batch-size 25`: Xuất các file `batches/batch_XXX_in.json`.
  * `python main.py auto-translate --video <slug>`: Tự động dịch toàn bộ `batch_XXX_in.json` → `batch_XXX_out.json` bằng `agy.EXE`.
  * `python main.py validate-translate --video <slug>`: Dùng Pydantic kiểm tra toàn bộ `batch_XXX_out.json` (khớp 100% ID, không rỗng, không chứa ký tự cấm `[]()*_/#&` trong `tts_text`).
  * `python main.py merge-translate --video <slug>`: Gộp thành `translated_vi.json` và xuất `vi.srt`.
  * `python main.py apply-overflow --video <slug>`: Validate `overflow_out.json` và cập nhật lại câu đã rút gọn vào `translated_vi.json` & `vi.srt`.

#### JSON Schema Chuẩn (Dùng cho Pydantic Validator)
* **Input Batch (`batches/batch_XXX_in.json`):**
```json
{
  "video_context": {
    "domain": "General / Tech Tutorial",
    "tone": "Tự nhiên, gần gũi (xưng 'mình - các bạn')",
    "glossary": {}
  },
  "prev_context": [{"id": 11, "en": "...", "vi": "..."}],
  "segments": [
    {"id": 12, "start": 42.10, "end": 45.60, "duration_sec": 3.50, "max_syllables": 14, "en": "..."}
  ],
  "next_context": [{"id": 13, "en": "..."}]
}
```
* **Input Overflow (`overflow_in.json`):**
```json
{
  "retry_segments": [
    {
      "id": 12,
      "en": "...",
      "current_tts_text": "...",
      "allowed_sec": 3.50,
      "actual_audio_sec": 4.65,
      "target_max_syllables": 11
    }
  ]
}
```
* **Output bắt buộc cho cả 2 Pass (`batch_XXX_out.json` & `overflow_out.json`):**
```json
{
  "segments": [
    {
      "id": 12,
      "vi_text": "Câu tiếng Việt chuẩn chính tả cho file SRT.",
      "tts_text": "Câu tiếng Việt đã chèn dấu câu ngắt nghỉ, sạch ký tự đặc biệt cho TTS.",
      "syllable_count": 14
    }
  ]
}
```

#### 2 file Prompt chuẩn trong thư mục `prompts/`
1. **`prompts/stage3_translate.md` (Pass 1):** Dịch ngữ cảnh, giữ nguyên 100% `id`, số âm tiết $\le$ `max_syllables`, tối ưu dấu câu ngắt nghỉ, sạch ký tự cấm `[]()*_/#&`.
2. **`prompts/stage3_condense.md` (Pass 2 - Overflow Retry):** Rút gọn `current_tts_text` sao cho số âm tiết $\le$ `target_max_syllables`, cắt bỏ từ đệm thừa, giữ nguyên ý chính của `en`.

### Stage 4: Tổng hợp Giọng đọc Tiếng Việt Cục bộ (`src/stage4_tts.py`)
* Sử dụng **`zeroweight-ai/ZeroTTS` 0.3.0** (`vendor/ZeroTTS`, 100% offline, đầu ra gốc 48kHz, không giới hạn tốc độ / không lỗi mạng):
  * **Chế độ GPU PyTorch (`device: "auto" | "cuda"`, `model.safetensors`):** Hỗ trợ **`synthesize_batch` ("Many texts at once")** sinh song song nhiều câu trong 1 CUDA graph replay (chỉ kích hoạt khi `cfg_scale <= 1.0`). Mặc định `batch_size: 8` tối ưu cho GTX 1050 Ti 4 GB VRAM, tự dọn CUDA cache trước/sau Stage 4 và tự động hạ bậc **`8 → 4 → 2 → 1 → CPU ONNX`** nếu gặp CUDA OOM hoặc lỗi GPU.
  * **Chế độ CPU ONNX (`device: "cpu"`):** Chạy ONNX Runtime với `intra_op_num_threads` giới hạn theo `max_cpu_percent`.
* Tự động tiền xử lý văn bản bằng **`zerotts.normalize_vi_text()`** trước khi tổng hợp giọng nói (mở rộng chính xác ngày tháng, giờ, số, phần trăm, phân số và từ viết tắt sang tiếng Việt nói chuẩn).
* Hỗ trợ **8 giọng đọc tiếng Việt tích hợp**:
  * **Nam:** `quangminh` (mặc định), `huuduc`, `giahuy`, `tiendat`.
  * **Nữ:** `maichi`, `baotrang`, `hamy`, `kimoanh`.
* Dùng `pydub` cắt bỏ khoảng lặng thừa ở đầu và cuối mỗi file audio (Silence Trimming), chuẩn hóa về `44.1kHz stereo PCM_16` vào `tts_raw/seg_XXXX.wav`.
* **Content-Hash Caching (`tts_raw/tts_manifest.json`):** Lưu checkpoint ngay sau từng macro-chunk/câu (kèm `device`, `batch_size`, `normalized_text`); khi Pass 2 rút gọn 1 vài câu bị tràn, Stage 4 chỉ tổng hợp lại đúng các câu thay đổi.

### Stage 5: Thuật toán Khớp Nhịp & Ngắt Giọng (`src/stage5_sync.py`)
1. **Gap Borrowing:** Với mỗi câu $i$, gọi $D_{\text{tts}}$ là thời lượng audio TTS, $D_{\text{orig}} = T_{\text{end}} - T_{\text{start}}$, và $G_{\text{next}} = T_{\text{start}}^{(i+1)} - T_{\text{end}}^{(i)}$. Thời lượng tối đa cho phép:
   $$D_{\text{max}} = D_{\text{orig}} + \max\big(0,\ \min(G_{\text{next}} - 0.15\text{s},\ 0.8\text{s})\big)$$
2. **Pitch-Preserving Time-Stretching (2 chiều — Tăng tốc & Giãn tốc độ nhẹ):**
   * Nếu $D_{\text{tts}} < D_{\text{orig}} \times 0.90$: Giãn nhẹ giữ nguyên cao độ với tốc độ $S = \max(0.85,\ D_{\text{tts}} / D_{\text{orig}})$ (`SLOWED`) để khớp sát thời lượng nói của nhân vật mà không bị ồm giọng.
   * Nếu $D_{\text{orig}} \times 0.90 \le D_{\text{tts}} \le D_{\text{max}}$: Giữ nguyên tốc độ $1.0\times$.
   * Nếu $D_{\text{tts}} > D_{\text{max}}$: Tính hệ số nén $R = \frac{D_{\text{tts}}}{D_{\text{max}}}$.
     * Nếu $R \le 1.25\times$: Dùng `pyrubberband` (hoặc tự fallback FFmpeg `atempo`) tăng tốc không méo giọng.
     * Nếu $R > 1.25\times$ và chưa vượt `max_retries`: Đưa `id` vào `overflow_in.json` để chạy Pass 2 rút gọn câu. Nếu đã hết lượt retry, ép tốc độ tối đa $1.35\times$.
   * **Cân bằng điểm đặt & Đồng bộ `vi.srt` (`sync_vi_srt: true`):** Dịch nhẹ `actual_start` tối đa `0.25s` nếu câu vẫn ngắn hơn `D_orig` một chút, rồi tự động ghi lại timestamp `vi.srt` khớp `[actual_start, actual_end]` để nhân vật, giọng đọc và phụ đề khớp 100%.
3. **Song song hóa Time-Stretching & NumPy In-Place Mixing:** Chạy `_time_stretch_wav` song song bằng `ThreadPoolExecutor(max_workers=compute_max_cpu_threads(cfg))` (kèm `-threads 1` cho từng tiến trình `ffmpeg atempo` con). Ghép toàn bộ đoạn thoại lên **1 mảng `numpy.float32` cấp phát sẵn** (`canvas[pos:end] += clip`, tự chuẩn hóa số kênh & sample rate qua `scipy.signal.resample_poly`, `np.clip` chống vỡ tiếng rồi ghi `PCM_16` qua `soundfile.write`) tạo `synced_vi_vocals.wav` trong ~3s cho video ~9 phút và xuất `sync_report.json`.

### Stage 6: Hòa âm & Xuất Video (`src/stage6_mux.py`)
* Chuẩn hóa âm lượng thoại `synced_vi_vocals.wav` bằng FFmpeg `loudnorm` ($-14.0\text{ LUFS}$, `TP -1.5 dB`, `LRA 11.0`).
* Trộn thoại với `no_vocals.wav` bằng `sidechaincompress` (**Auto-Ducking**) + `alimiter=limit=0.95` chống méo tiếng (tự động hạ `-18 dB` nếu Stage 1 bật `--skip-separate`).
* Mux vào video gốc dùng `-c:v copy` (không render lại hình ảnh), audio AAC `192k` (`vie`), nhúng soft-sub `vi.srt` (`mov_text`, `vie`), xuất `video_vidub.mp4` với `-movflags +faststart`.

### Web Studio (`web/` + `frontend/`)
* **Backend (`web/app.py`, `web/job_manager.py`):**
  * Hàng đợi **Single-Active-Job Queue** (chạy 1 video/lần, tránh tràn VRAM GTX 1050 Ti).
  * Tự động điều phối Stage 1 → 6 + tự động chạy vòng lặp Overflow Retry (Pass 2) qua `agy.EXE`.
  * Streaming upload (`POST /api/upload`), SSE realtime logs (`GET /api/jobs/{id}/events`), HTTP Range video streaming (`GET /api/projects/{slug}/video`), WebVTT/SRT subtitles (`GET /api/projects/{slug}/subtitle/{lang}`), lịch sử dự án (`GET /api/projects`).
* **Frontend (`frontend/`):** React 19 + Vite + TypeScript + Tailwind CSS v4 (dark-mode), build tĩnh vào `frontend/dist/` để FastAPI phục vụ trực tiếp.
* **Khởi động nhanh trên Windows:** Nhấp đúp `start_web.bat` (hoặc `.\start_web` trong PowerShell) để mở `http://127.0.0.1:8001` (worktree `feat/zerotts-gpu`, đổi được qua biến `PORT`); dùng `Ctrl+C` hoặc `stop_web.bat` để dừng hẳn server.

---

## 5. Cấu trúc Thư mục Dự án

```text
long_tieng/
├── PRD_Auto_ViDub_Pipeline.md  # File đặc tả chuẩn này (v3.0)
├── PROJECT_STATE.md            # Trạng thái dự án & kết quả kiểm thử thực tế
├── todo.md                     # Checklist các Phase
├── .env / .env.example         # Biến môi trường cục bộ
├── .gitignore                  # Loại trừ .env, .venv, workspace/*, media nặng
├── config.yaml                 # Cấu hình GPU, WhisperX, agy.EXE, ZeroTTS, Sync, Ducking, Web
├── requirements.txt            # Toàn bộ thư viện Python miễn phí
├── main.py                     # CLI Entrypoint (Typer + Rich)
├── start_web.bat               # Launcher 1-click khởi động Web Studio
├── stop_web.bat                # Dừng hẳn Web Studio trên cổng 8000
├── prompts/
│   ├── stage3_translate.md     # Prompt Pass 1 (Dịch thuật)
│   └── stage3_condense.md      # Prompt Pass 2 (Rút gọn câu tràn giờ)
├── src/
│   ├── __init__.py
│   ├── config.py               # Pydantic config loader & Windows-safe helpers
│   ├── stage1_demucs_rs.py     # Demucs-RS backend: Persistent --mcp Vulkan daemon + streaming raw-vocals
│   ├── stage1_separate.py      # FFmpeg + Dual-Engine Chunked Demucs (PyTorch CUDA / Demucs-RS Vulkan)
│   ├── stage2_tinyasr.py       # TinyASR backend: auto-gunzip/download model + native Rust CLI runner
│   ├── stage2_transcribe.py    # Dual-engine ASR (TinyASR mặc định / WhisperX GPU) + Smart Segmentation
│   ├── stage3_translate.py     # Prepare, Pydantic Validate, Merge, Apply Overflow
│   ├── stage3_auto_agy.py      # Tự động chạy Pass 1 & Pass 2 bằng agy.EXE (3 luồng)
│   ├── stage4_tts.py           # ZeroTTS offline 48kHz + pydub silence trimming + hash cache
│   ├── stage5_sync.py          # Gap Borrowing + Parallel Time-Stretching + NumPy In-Place Mixing
│   └── stage6_mux.py           # Loudnorm + Auto-Ducking + Mux (-c:v copy + soft-sub)
├── tools/
│   └── tinyasr_cli/            # Native Rust CLI wrapper cho dkaraush/tinyasr (target/ gitignored)
├── web/
│   ├── __init__.py
│   ├── job_manager.py          # Single-active-job queue, SSE broadcaster, log capture
│   └── app.py                  # FastAPI REST + SSE + Range stream + Static SPA
├── frontend/                   # React + Vite + TypeScript + Tailwind CSS v4 (build -> dist/)
├── video_demo/                 # Thư mục chứa video demo cục bộ (gitignored)
└── workspace/                  # Lưu file tạm, batches & output theo từng video (gitignored)
```

---

## 6. Lộ trình Triển khai & Trạng thái Thực tế

| Phase | Nội dung | Trạng thái | Kết quả Kiểm chứng Thực tế (GTX 1050 Ti 4 GB) |
| :--- | :--- | :--- | :--- |
| **Phase 1** | Setup & Scaffolding (`.env`, `config.yaml`, `requirements.txt`, `prompts/`, `src/`, `main.py`, kiểm tra `ffmpeg`) | **Done** | `.venv` Python 3.12.10, FFmpeg 9.0.2, `main.py check-env` PASS |
| **Phase 2** | Stage 1 (Demucs GPU anti-OOM) & Stage 2 (WhisperX GPU `int8` + Smart Segmentation) | **Done** | Full video 8p53s: Stage 1 **1p38s** (0 OOM), Stage 2 **2p14s** (113 segments) |
| **Phase 3** | Stage 3 (`prepare/validate/merge/apply-overflow` + `auto-translate` bằng `agy.EXE`) | **Done** | 5/5 batch (113/113 câu) PASS Pydantic; `auto-translate` 8/8 PASS trong 21s |
| **Phase 4** | Stage 4 (**ZeroTTS offline 48kHz**) & Stage 5 (Gap Borrowing + Time-Stretching + Overflow Retry) | **Done** | 113/113 câu ZeroTTS (`quangminh`) 0 lỗi; **113/113 câu đạt `1.00x`** (0 overflow) |
| **Phase 5** | Stage 6 (Loudnorm + Auto-Ducking + Mux `-c:v copy` + soft-sub) & Full End-to-End Test | **Done** | Xuất `video_vidub.mp4` (`88.47 MB`, `533.30s`, H.264 + AAC `vie` + soft-sub) trong 51s |
| **Phase 6** | **Auto-ViDub Web Studio** (FastAPI + React/Vite/Tailwind SPA + `agy.EXE` auto + `start_web.bat`) | **Done** | Build `frontend/dist/` (0 lỗi TS); kiểm thử live PASS |
| **Phase 7** | **ZeroTTS 0.3.0 GPU + `synthesize_batch`, Stage 5 NumPy Sync & Stage 1 Chunked Demucs** (`vendor/ZeroTTS`, OOM fallback, NumPy mixing, chunk 600s + crossfade 2s) | **Done** | GTX 1050 Ti: Stage 4 GPU ~3s vs CPU ~49s (~16×); Stage 5 (113 câu): **~91s → 3.24s** (~28×); Stage 1 Chunked Demucs PASS 0-sample drift |
| **Phase 8** | **Stage 2 TinyASR Rust SIMD INT4 (Mặc định, Song song WhisperX)** (`tools/tinyasr_cli`, `src/stage2_tinyasr.py`, dual-engine CLI & Web Studio) | **Done** | Full 8p53s: TinyASR **27.81s** decode (**29.55s** tổng, `RTF = 0.052`, **0 MB VRAM**, 116 segments) vs WhisperX **~2p14s** (~4.5×); WhisperX fallback PASS |
| **Phase 9** | **Stage 1 Dual-Engine `demucs-rs` (`--mcp` Persistent Daemon Vulkan GPU) song song PyTorch Demucs** (`src/stage1_demucs_rs.py`, `DemucsRsDaemon`, auto-shutdown VRAM, CLI & Web Studio) | **Done** | GTX 1050 Ti (3p51s / `230.97s`): `demucs_rs` Cold **164.43s** → Warm Daemon **104.24s** (**tiết kiệm 60.20s**, 0-sample drift, `vocals corr 0.9953`, nhả VRAM `2322→895 MiB`) vs `demucs_py` CUDA **55.03s** (~1.89× nhanh hơn) |
