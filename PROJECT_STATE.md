# PROJECT_STATE — Auto-ViDub Pipeline

**Cập nhật lần cuối:** 2026-12-26  
**Trạng thái dự án:** **HOÀN THÀNH TOÀN BỘ 5 PHASE & LỒNG TIẾNG TRỌN VẸN FULL VIDEO DEMO (8p53s)**

---

## 1. Kiến trúc Runtime đã Tối ưu cho Windows + GTX 1050 Ti (4 GB VRAM)
- **PyTorch CUDA:** `torch==2.6.0+cu124`, `torchaudio==2.6.0+cu124`, `torchvision==0.21.0+cu124` (hỗ trợ gốc Pascal `sm_61` của GTX 1050 Ti).
- **Stage 1 (`Demucs htdemucs` trên GPU):** Tự động kích hoạt chế độ chống tràn VRAM 4 GB (`PYTORCH_CUDA_ALLOC_CONF=max_split_size_mb:128`, `--segment 5` với fallback `5 → 4 → 3 → CPU`, `--shifts 0`, `--overlap 0.15`). Tách toàn bộ 8p53s chỉ mất **1 phút 38 giây**.
- **Stage 2 (`WhisperX medium` trên GPU):** Dùng `cuda` với `compute_type=int8`, `batch_size=2` (auto-cap `<= 2` cho GPU `<= 4.5 GB` VRAM, chống WDDM swap sang RAM). Nhận diện + Forced Alignment toàn bộ 8p53s chỉ mất **2 phút 14 giây** (113 segments).
- **Stage 3 (`Google Gemini Helium Low`):** Chia 5 batch (`batch_001`–`batch_005`), dịch song song 5 subagent, PASS validation 113/113 segments.
- **Stage 4 (`ZeroTTS` — `zeroweight-ai/ZeroTTS`):** Thay thế hoàn toàn Microsoft Edge-TTS bằng mô hình TTS tiếng Việt cục bộ ONNX (100% offline, 0 rate-limit, 48kHz). 8 giọng tích hợp (`quangminh`, `huuduc`, `giahuy`, `tiendat`, `maichi`, `baotrang`, `hamy`, `kimoanh`).
- **Stage 5 (`Sync Engine`):** Gap Borrowing + FFmpeg `atempo`. Đạt **113/113 segments ở tốc độ tự nhiên `1.00x` (0 overflow)**.
- **Stage 6 (`Mixing & Muxing`):** `loudnorm -14.0 LUFS` + `sidechaincompress` Auto-Ducking + `-c:v copy` + soft-sub `vi.srt`.

---

## 2. Thành phẩm Full Video Demo
- **Video thành phẩm:** `workspace/the_home_repo_the_effortless_multi_repo_agent_setup/video_vidub.mp4` (`88.47 MB`, `533.30s`)
  - Video: H.264 `1920x1080` (copy nguyên bản)
  - Audio: AAC `44100 Hz` stereo (`language=vie`, giọng nam `quangminh` từ ZeroTTS)
  - Subtitle: `mov_text` (`language=vie`)
- **Phụ đề tiếng Việt:** `workspace/the_home_repo_the_effortless_multi_repo_agent_setup/vi.srt`
