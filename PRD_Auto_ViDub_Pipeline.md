# Product Requirements Document (PRD): Auto-ViDub Pipeline (All-in-One)

**Phiên bản:** 2.0 (All-in-One Self-Contained Spec for Google Antigravity)  
**Vai trò thiết kế:** Principal Architect  
**Môi trường phát triển mục tiêu:** Google Antigravity (Agentic IDE) + Windows (Python 3.12+)  
**Mục tiêu cốt lõi:** Xây dựng hệ thống tự động hóa hoàn toàn quy trình từ Video gốc $\rightarrow$ Tách nền/Giọng nói $\rightarrow$ Tạo SRT chuẩn dấu câu & timestamp $\rightarrow$ Dịch thuật ngữ cảnh & căn chỉnh độ dài bằng **Google Gemini (Helium Low)** trong Google Antigravity $\rightarrow$ Lồng tiếng Việt tự nhiên, ngắt nghỉ khớp tuyệt đối với video gốc bằng 100% thư viện GitHub miễn phí.

---

## 1. Quy tắc Kiến trúc Bắt buộc (Core Architectural Rules)

Mọi code do Agent sinh ra bắt buộc phải tuân thủ 4 nguyên tắc sau:
1. **Modular & Resumable Pipeline:** Tách biệt rõ 6 stage. Mọi stage lưu checkpoint trung gian (JSON/WAV/SRT) vào `workspace/<video_slug>/`. Nếu chạy lại, tự động skip các stage đã hoàn thành trừ khi có cờ `--force`.
2. **Windows-Safe & UTF-8 First:** Dùng `pathlib.Path` cho mọi đường dẫn. Mọi thao tác đọc/ghi text, JSON, SRT bắt buộc dùng `encoding="utf-8"`. Subprocess gọi `ffmpeg`/`ffprobe`/`demucs` phải bắt lỗi và in rõ `stderr`.
3. **Hardware Fallback:** WhisperX và Demucs tự động nhận diện CUDA (GPU); nếu không có GPU hoặc thiếu VRAM, tự động fallback sang CPU (`int8` cho WhisperX) thay vì crash.
4. **Zero Paid API:** Không sử dụng bất kỳ API trả phí bên ngoài nào. Khâu dịch thuật dùng cơ chế xuất/nhập file JSON cục bộ để **Google Gemini (Helium Low)** trong Google Antigravity trực tiếp đọc và ghi kết quả.

---

## 2. Tech Stack (100% Free GitHub Libs + Antigravity Native)

| Giai đoạn | Chức năng | Thư viện / Công cụ | Lý do lựa chọn |
| :--- | :--- | :--- | :--- |
| **Core Runtime** | Ngôn ngữ & Validation | **Python 3.12+**, `pydantic`, `rich`, `typer` | Mạnh về AI/Audio, validate JSON chặt chẽ, CLI đẹp. |
| **Media I/O** | Tách/Ghép Audio-Video | **FFmpeg** (`ffmpeg-python`) | Xử lý cực nhanh, hỗ trợ filter `atempo`, `loudnorm`, `sidechaincompress`. |
| **Stage 1: Separation** | Tách giọng & Nhạc nền | **`facebookresearch/demucs`** (`htdemucs`) | Tách Vocal và BGM/SFX sắc nét nhất, giữ nguyên nhạc nền gốc. |
| **Stage 2: ASR & Align** | Speech-to-Text + Dấu câu | **`m-bain/whisperX`** (`faster-whisper`) | Nhanh gấp $4\times$, căn chỉnh timestamp từng mili-giây, tự phục hồi dấu câu. |
| **Stage 3: Translation** | Dịch ngữ cảnh & Căn nhịp | **Google Gemini (Helium Low)** @ Antigravity | Chạy trực tiếp qua Agentic Workflow, tối ưu dấu câu & độ dài câu dịch. |
| **Stage 4: TTS** | Giọng đọc Tiếng Việt | **`rany2/edge-tts`** (`vi-VN-NamMinhNeural` / `vi-VN-HoaiMyNeural`) | Miễn phí, không cần GPU, giọng tự nhiên, tôn trọng dấu câu ngắt nghỉ. |
| **Stage 5: Sync Engine** | Khớp nhịp & Co giãn tốc độ | **`bmcfee/pyrubberband`** (hoặc FFmpeg `atempo`) + `pydub` | Co giãn thời lượng giữ nguyên cao độ (pitch-preserving) + Gap Borrowing. |
| **Stage 6: Mixing** | Hòa âm & Xuất Video | **FFmpeg** (`loudnorm` + `sidechaincompress`) | Tự động giảm nhạc nền (Auto-Ducking) khi có thoại, mux `-c:v copy`. |

---

## 3. Luồng Dữ liệu (Data Pipeline)

```text
[Input Video (.mp4/.mkv)]
       │
       ▼ (FFmpeg)
[Raw Audio (.wav 44.1kHz)]
       │
       ▼ (Stage 1: Demucs - htdemucs)
       ├──► [no_vocals.wav] (Nhạc nền & SFX gốc) ─────────────────────────┐
       └──► [vocals.wav] (Giọng nói gốc)                                  │
                 │                                                        │
                 ▼ (Stage 2: WhisperX + Forced Alignment)                 │
       [source.json & source.srt] (Chuẩn dấu câu, timestamp ms)           │
                 │                                                        │
                 ▼ (Stage 3: Python Batching <-> Gemini Helium Low)       │
       [translated_vi.json & vi.srt] (Khớp âm tiết, chuẩn dấu câu TTS)    │
                 │                                                        │
                 ▼ (Stage 4: Edge-TTS + Silence Trimming)                 │
       [Raw TTS Segments (.wav)] ──(Nếu tràn giờ -> Loop về Stage 3)      │
                 │                                                        │
                 ▼ (Stage 5: Sync Engine - Gap Borrowing + Rubberband)    │
       [synced_vi_vocals.wav] (Khớp timeline tuyệt đối với video gốc)     │
                 │                                                        │
                 ▼ (Stage 6: FFmpeg Auto-Ducking & Muxing) ◄──────────────┘
[Output Video: video_vidub.mp4] + [vi.srt]
```

---

## 4. Đặc tả Kỹ thuật Chi tiết từng Giai đoạn

### Stage 1: Tách Vocal & Nhạc nền (`src/stage1_separate.py`)
* Trích xuất audio `.wav` (stereo, 44.1kHz) bằng FFmpeg.
* Chạy `demucs --two-stems=vocals -n htdemucs` tách thành `vocals.wav` và `no_vocals.wav`.
* Hỗ trợ cờ `--skip-separate` (nếu bỏ qua, tự động hạ âm lượng track gốc xuống $-18\text{ dB}$ khi mix).

### Stage 2: Tạo SRT chuẩn dấu câu & Timestamp (`src/stage2_transcribe.py`)
* Chạy `WhisperX` (mặc định `medium` hoặc `large-v3` tùy VRAM) kèm VAD để chống lặp chữ (hallucination).
* Chạy `whisperx.align()` lấy timestamp cấp độ từ.
* **Smart Segmentation:** Ưu tiên ngắt đoạn tại `.`, `?`, `!`, hoặc `,` khi khoảng lặng $> 0.4\text{s}$. Độ dài mỗi block SRT từ $1.5\text{s}$ đến $7.0\text{s}$. Xuất ra `source.json` và `source.srt`.

### Stage 3: Dịch thuật & Kiểm soát Nhịp điệu (`src/stage3_translate.py`)
Tách thành **2 Pass** phối hợp giữa Python (chia batch + validate bằng Pydantic) và **Google Gemini Helium Low** (đọc/ghi JSON trực tiếp trong Antigravity):

* **Thông số kỹ thuật bắt buộc:**
  * Công thức ngân sách âm tiết: $\text{max\_syllables} = \max(3, \lfloor \text{duration\_sec} \times 4.2 \rfloor)$.
  * Kích thước lô (Batch Size): `20` đến `25` segments/file (`batch_001_in.json`, ...).
  * Sliding Window: Kèm `2` câu trước (`prev_context`) và `2` câu sau (`next_context`).
  * Vòng lặp rút gọn (Overflow Retry): Tối đa `2` vòng (`max_retries = 2`).
* **Các lệnh CLI của Stage 3:**
  * `python main.py prepare-translate --video <slug> --batch-size 25`: Xuất các file `batch_XXX_in.json`.
  * `python main.py validate-translate --video <slug>`: Dùng Pydantic kiểm tra toàn bộ `batch_XXX_out.json` (khớp 100% ID, không rỗng, không chứa ký tự cấm `[]()*_/#&` trong `tts_text`).
  * `python main.py merge-translate --video <slug>`: Gộp thành `translated_vi.json` và xuất `vi.srt`.
  * `python main.py apply-overflow --video <slug>`: Validate `overflow_out.json` và cập nhật lại câu đã rút gọn vào `translated_vi.json`.

#### JSON Schema Chuẩn (Dùng cho Pydantic Validator)
* **Input Batch (`batch_XXX_in.json`):**
```json
{
  "video_context": {
    "domain": "General / Tutorial",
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
      "tts_text": "Câu tiếng Việt đã chèn dấu câu ngắt nghỉ, sạch ký tự đặc biệt cho edge-tts.",
      "syllable_count": 14
    }
  ]
}
```

#### Nội dung 2 file Prompt mẫu (Agent tự động tạo trong thư mục `prompts/`)
1. **File `prompts/stage3_translate.md` (Pass 1):**
   * *Role:* Đạo diễn lồng tiếng Việt tối ưu cho `edge-tts` (`vi-VN-NamMinhNeural` / `vi-VN-HoaiMyNeural`).
   * *Rules:* Giữ nguyên 100% `id` trong `segments` (không dịch `prev_context`/`next_context`). Số âm tiết $\le$ `max_syllables`. Dùng `,` để ngắt hơi ngắn, `.`/`?`/`!` để kết thúc câu có ngữ điệu, `...` để nhấn nhá; nếu câu dang dở nối sang `id` sau thì không đặt dấu `.` cụt. Trong `tts_text`, bỏ toàn bộ `[]()*_/#&`, đổi số/`%`/từ viết tắt sang chữ đọc được (vd: `50%` $\rightarrow$ `năm mươi phần trăm`). Chỉ trả về 1 khối JSON hợp lệ.
2. **File `prompts/stage3_condense.md` (Pass 2 - Overflow Retry):**
   * *Role:* Biên tập viên rút gọn thoại bị tràn giờ.
   * *Rules:* Rút gọn `current_tts_text` sao cho số âm tiết $\le$ `target_max_syllables` nhưng vẫn giữ ý chính của `en`. Cắt bỏ từ đệm thừa ("thì", "là", "mà", "của việc", "một cách"). Giữ sạch `tts_text` không chứa ký tự cấm. Chỉ trả về 1 khối JSON hợp lệ đúng `id`.

### Stage 4: Tổng hợp Giọng đọc Tiếng Việt (`src/stage4_tts.py`)
* Đọc `tts_text` từ `translated_vi.json`, gọi `edge-tts` bất đồng bộ (`asyncio`) sinh từng file audio theo `id`.
* Dùng `pydub` cắt bỏ khoảng lặng thừa ở đầu và cuối mỗi file audio (Silence Trimming).

### Stage 5: Thuật toán Khớp Nhịp & Ngắt Giọng (`src/stage5_sync.py`)
1. **Gap Borrowing:** Với mỗi câu $i$, gọi $D_{\text{tts}}$ là thời lượng audio TTS, $D_{\text{orig}} = T_{\text{end}} - T_{\text{start}}$, và $G_{\text{next}} = T_{\text{start}}^{(i+1)} - T_{\text{end}}^{(i)}$. Thời lượng tối đa cho phép:
   $$D_{\text{max}} = D_{\text{orig}} + \min(G_{\text{next}} - 0.15\text{s}, 0.8\text{s})$$
2. **Pitch-Preserving Time-Stretching:**
   * Nếu $D_{\text{tts}} \le D_{\text{max}}$: Giữ nguyên tốc độ $1.0\times$.
   * Nếu $D_{\text{tts}} > D_{\text{max}}$: Tính hệ số nén $R = \frac{D_{\text{tts}}}{D_{\text{max}}}$.
     * Nếu $R \le 1.25\times$: Dùng `pyrubberband` (hoặc FFmpeg `atempo`) tăng tốc không méo giọng.
     * Nếu $R > 1.25\times$ và chưa vượt `max_retries`: Đưa `id` vào `overflow_in.json` để chạy Pass 2 rút gọn câu. Nếu đã hết lượt retry, ép tốc độ tối đa $1.35\times$.

### Stage 6: Hòa âm & Xuất Video (`src/stage6_mux.py`)
* Ghép toàn bộ đoạn TTS đã sync lên track trống đúng độ dài video gốc (`synced_vi_vocals.wav`).
* Chuẩn hóa âm lượng thoại bằng FFmpeg `loudnorm` ($-14\text{ LUFS}$).
* Trộn `synced_vi_vocals.wav` với `no_vocals.wav` bằng `sidechaincompress` (Auto-Ducking).
* Mux vào video gốc dùng `-c:v copy` (không render lại hình ảnh), kèm tùy chọn nhúng soft-sub `vi.srt`.

---

## 5. Cấu trúc Thư mục Dự án

```text
auto-vidub/
├── PRD_Auto_ViDub_Pipeline.md  # File đặc tả gốc này
├── PROJECT_STATE.md            # Agent tự tạo & cập nhật tiến độ
├── todo.md                     # Agent tự tạo checklist từng Phase
├── main.py                     # CLI Entrypoint (Typer)
├── config.yaml                 # Cấu hình giọng đọc, model WhisperX, ngưỡng tốc độ
├── requirements.txt            # Thư viện Python miễn phí
├── prompts/
│   ├── stage3_translate.md     # Prompt Pass 1 (Dịch thuật)
│   └── stage3_condense.md      # Prompt Pass 2 (Rút gọn câu tràn giờ)
├── src/
│   ├── stage1_separate.py
│   ├── stage2_transcribe.py
│   ├── stage3_translate.py     # Prepare, Pydantic Validate, Merge, Apply Overflow
│   ├── stage4_tts.py
│   ├── stage5_sync.py
│   └── stage6_mux.py
└── workspace/                  # Lưu file tạm, batches & output theo từng video
```

---

## 6. Lộ trình Triển khai & Chỉ thị cho Antigravity Agent (Execution Directive)

**CHỈ THỊ BẮT BUỘC CHO AGENT:**  
Tuyệt đối **KHÔNG code toàn bộ dự án trong 1 lần**. Thực hiện nghiêm ngặt theo 5 Phase sau. Ở mỗi Phase: (1) Code sạch, đủ type hints; (2) Cung cấp lệnh CLI để user test ngay trên Windows; (3) Cập nhật `PROJECT_STATE.md` & `todo.md`; (4) **DỪNG LẠI** chờ user xác nhận mới làm Phase kế tiếp.

* **Phase 1 — Setup & Scaffolding:** Kiểm tra `ffmpeg`, tạo `PROJECT_STATE.md`, `todo.md`, cấu trúc thư mục, `config.yaml`, `requirements.txt`, khung `main.py` và 2 file prompt trong `prompts/`.
* **Phase 2 — Audio Separation & ASR (Stage 1 & 2):** Code `stage1_separate.py` (Demucs) và `stage2_transcribe.py` (WhisperX + Smart Segmentation). Test xuất `source.srt` trên 1 video ngắn.
* **Phase 3 — Translation Pipeline (Stage 3):** Code `stage3_translate.py` đầy đủ 4 lệnh (`prepare-translate`, `validate-translate`, `merge-translate`, `apply-overflow`) kèm Pydantic validator. Chạy thử dịch 1 batch bằng Gemini Helium Low.
* **Phase 4 — TTS & Sync Engine (Stage 4 & 5):** Code `stage4_tts.py` (`edge-tts` bất đồng bộ + trim silence) và `stage5_sync.py` (Gap Borrowing + Time-Stretching + xuất `overflow_in.json` khi tràn).
* **Phase 5 — Mixing & End-to-End Test (Stage 6):** Code `stage6_mux.py` (Auto-Ducking + Mux `-c:v copy`) và chạy test trọn vẹn từ đầu đến cuối ra file `video_vidub.mp4`.