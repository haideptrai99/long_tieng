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
- [x] Cài đặt `torch`, `torchaudio`, `ffmpeg-python`, `soundfile`, `demucs`, `whisperx` vào `.venv`
- [x] Triển khai `src/stage1_separate.py` (tách WAV 44.1kHz stereo + `demucs htdemucs` + `--skip-separate` + CUDA→CPU fallback + checkpoint)
- [x] Triển khai `src/stage2_transcribe.py` (WhisperX + VAD + `whisperx.align()` + Smart Segmentation + CPU `int8` fallback + checkpoint)
- [x] Chạy test tạo `source.json` & `source.srt` trên clip 30 giây (`workspace/test_clip_30s/`) và kiểm thử resumable checkpoint

## Phase 3 — Translation Pipeline (Stage 3)
- [x] Triển khai `src/stage3_translate.py` với Pydantic validator
- [x] Hoàn thiện 4 lệnh CLI: `prepare-translate`, `validate-translate`, `merge-translate`, `apply-overflow`
- [x] Chạy thử dịch `batch_001_in.json` bằng Google Gemini (Helium Low), validate PASS 8/8 và merge ra `translated_vi.json` & `vi.srt`

## Phase 4 — TTS & Sync Engine (Stage 4 & 5)
- [x] Cài đặt `edge-tts`, `pydub`, `pyrubberband` (fallback FFmpeg `atempo`) vào `.venv`
- [x] Triển khai `src/stage4_tts.py` (async `edge-tts` + `pydub` silence trimming + content-hash cache)
- [x] Triển khai `src/stage5_sync.py` (Gap Borrowing + Time-Stretching + xuất `overflow_in.json` khi $R > 1.25\times$ + ghép `synced_vi_vocals.wav`)
- [x] Kiểm thử trọn vẹn vòng lặp Overflow Retry (Pass 2) trên ID 8 bằng Gemini Helium Low → `apply-overflow` → `tts` → `sync --force` (đạt 8/8 `1.00x`, 0 overflow)

## Phase 5 — Mixing & End-to-End Test (Stage 6)
- [x] Triển khai `src/stage6_mux.py` (`loudnorm -14 LUFS`, `sidechaincompress` Auto-Ducking, mux `-c:v copy` + soft-sub `vi.srt`)
- [x] Chạy test End-to-End xuất `workspace/test_clip_30s/video_vidub.mp4` và kiểm chứng đầy đủ 3 stream (H.264 + AAC `vie` + `mov_text` `vie`) bằng `ffprobe`
