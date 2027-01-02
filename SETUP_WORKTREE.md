# Hướng dẫn Sử dụng `setup_worktree.ps1`

Tài liệu này mô tả chi tiết cách hoạt động, toàn bộ tham số, quy trình tự động và các tình huống sử dụng thực tế của script [`setup_worktree.ps1`](setup_worktree.ps1) trên **Windows PowerShell 5.1+**.

---

## 1. Mục đích & 2 chế độ hoạt động

[`setup_worktree.ps1`](setup_worktree.ps1) tự động hóa toàn bộ quá trình cài đặt môi trường **Auto-ViDub** theo nguyên tắc **độc lập giữa các git worktree** (không dùng chung thư mục `vendor/` hay `node_modules/` để tránh xung đột phiên bản):

1. **Chế độ tạo Git Worktree mới (truyền `-Branch`):** Tự động chạy `git worktree add`, sao chép nhanh `vendor/` từ worktree nguồn (loại trừ rác build `target/`), tạo `.venv` siêu tốc bằng `uv` hardlink (hoặc junction với `-ShareVenv`), build Rust CLI, cài Frontend và kiểm tra môi trường.
2. **Chế độ setup trong worktree hiện tại (không truyền `-Branch`):** Bỏ qua bước tạo git worktree và thiết lập trực tiếp ngay trong thư mục chứa script.

---

## 2. Yêu cầu tiên quyết

| Công cụ | Bắt buộc? | Ghi chú |
|---|---|---|
| **Windows PowerShell 5.1+** | Có | Script dùng chuẩn PowerShell 5.1 (tương thích mặc định trên Windows 10/11). |
| **Git for Windows** (`git`) | Có | Dùng để tạo worktree và clone repo `vendor/`. |
| **Python 3.12+** (`python`) | Có *(trừ khi `-SkipVenv`)* | Tạo môi trường ảo `.venv`. |
| **`uv`** (`uv`) | Khuyến nghị | Tăng tốc tạo `.venv` độc lập bằng NTFS hardlink cache cùng ổ (`<Drive>:\.uv-cache`). Tự fallback sang `pip` nếu chưa cài. |
| **Rust / Cargo >= 1.85** (`cargo`, `rustc`) | Có *(trừ khi `-SkipRustBuild`)* | Hỗ trợ edition 2024 để build `tools/tinyasr_cli` và `demucs-rs` (nếu build từ mã nguồn). |
| **Node.js / npm** (`npm`) | Tùy chọn | Cần khi chưa có `frontend/node_modules` hoặc muốn build `frontend/dist/`. Nếu thiếu `npm`, script chỉ cảnh báo và bỏ qua bước Frontend. |
| **FFmpeg & FFprobe** (`ffmpeg`) | Khuyến nghị | Không chặn quá trình cài đặt nhưng cần có trên `PATH` để pipeline chạy. |

---

## 3. Bảng tra cứu đầy đủ các tham số (Parameters)

| Tham số | Kiểu | Mặc định | Mô tả |
|---|---|---|---|
| `-Branch` | `string` | `""` | Tên nhánh Git cần tạo worktree mới (ví dụ `feat/my-feature`). Nếu để trống, script setup trực tiếp trong worktree hiện tại. |
| `-WorktreePath` | `string` | `""` | Đường dẫn thư mục worktree mới (chỉ dùng kèm `-Branch`). Nếu để trống, tự đặt tại `..\long_tieng-<slug>` (bỏ tiền tố `feat/`, `fix/`, `chore/`, `refactor/`, `perf/`). |
| `-BaseRef` | `string` | `"HEAD"` | Nhánh/commit gốc để tách nhánh mới khi `-Branch` chưa tồn tại (ví dụ `main`, `feat/demucs-rs`). |
| `-CpuOnly` | `switch` | `$false` | Bỏ qua cài đặt/ghim PyTorch CUDA 12.4 (`torch==2.6.0+cu124`). PyTorch bản CPU mặc định từ PyPI sẽ được kéo làm dependency; phù hợp máy không có GPU NVIDIA. |
| `-FreshVendor` | `switch` | `$false` | Không copy `vendor/` từ worktree nguồn khi tạo worktree mới; ép clone/build/tải mới toàn bộ từ GitHub. |
| `-ShareVenv` | `switch` | `$false` | Khi tạo worktree mới, tạo **NTFS Junction** `.venv` trỏ về `.venv` của worktree nguồn (~0.1 giây, 0 MB dung lượng) thay vì tạo `.venv` riêng. Dùng khi nhánh mới không thay đổi thư viện Python. |
| `-UvCacheDir` | `string` | `""` | Thư mục cache cho `uv`. Mặc định là `<Drive>:\.uv-cache` (cùng phân vùng ổ đĩa với worktree để NTFS hardlink hoạt động). |
| `-SkipVenv` | `switch` | `$false` | Bỏ qua hoàn toàn Bước 4 (tạo/cài `.venv` Python). |
| `-SkipRustBuild` | `switch` | `$false` | Bỏ qua Bước 3 (build `tools/tinyasr_cli`) và không dùng `cargo` để build `demucs-rs`. |
| `-RebuildDemucsRs` | `switch` | `$false` | Ép build lại (hoặc tải lại nếu kèm `-UseDemucsRsRelease`) binary `vendor/demucs_rs/demucs.exe` ngay cả khi đã tồn tại. |
| `-UseDemucsRsRelease` | `switch` | `$false` | Tải nhanh gói release dựng sẵn `demucs-rs v0.3.4` (chế độ one-shot) từ GitHub thay vì build từ mã nguồn `main` (có `--mcp` daemon). |
| `-SkipFrontend` | `switch` | `$false` | Bỏ qua hoàn toàn Bước 5 (cài `frontend/node_modules` và build `frontend/dist/`). |
| `-RebuildFrontend` | `switch` | `$false` | Ép chạy lại `npm run build` để tạo mới `frontend/dist/` ngay cả khi `frontend/dist/index.html` đã tồn tại. |

---

## 4. Quy trình 7 bước tự động của Script

### Bước 0 — Tạo Git Worktree mới *(chỉ chạy khi có `-Branch`)*
- Chuẩn hóa tên nhánh thành `<slug>` để tạo đường dẫn mặc định `..\long_tieng-<slug>` (nếu không truyền `-WorktreePath`).
- Nếu thư mục đích đã tồn tại: giữ nguyên và chạy setup trực tiếp bên trong.
- Nếu chưa tồn tại:
  - Nhánh đã có local: chạy `git worktree add "<WorktreePath>" "<Branch>"`.
  - Nhánh chưa có: chạy `git worktree add -b "<Branch>" "<WorktreePath>" "<BaseRef>"`.
- Chuyển `$RepoRoot` sang worktree mới để các bước 1 → 6 thao tác hoàn toàn trong worktree đó.

### Bước 1 — Kiểm tra công cụ hệ thống
- Kiểm tra `git` (bắt buộc), `python` (bắt buộc nếu không `-SkipVenv`) và cảnh báo nếu chưa có `ffmpeg` trên `PATH`.

### Bước 2 — Thiết lập thư mục `vendor/` độc lập
Quản lý 5 thành phần bên trong `vendor/`:
1. `vendor/ZeroTTS` — Engine TTS tiếng Việt 48kHz (`zeroweight-ai/ZeroTTS`).
2. `vendor/tinyasr` — Mã nguồn TinyASR Rust SIMD (`dkaraush/tinyasr`, ~1.3 GB).
3. `vendor/tinyasr_models` — Các model TinyASR đã cache sẵn (~38.6 MB).
4. `vendor/demucs-rs` — Mã nguồn Demucs-RS (`nikhilunni/demucs-rs`), luôn loại trừ thư mục `target/` (~1.2 GB rác build).
5. `vendor/demucs_rs/demucs.exe` — Binary Demucs-RS đã biên dịch release (hỗ trợ `--mcp` daemon).

**Cơ chế thông minh:**
- Khi tạo worktree mới và **không** bật `-FreshVendor`: copy độc lập từ worktree nguồn bằng `robocopy /E /MT:8 /XD target` (nhanh hơn nhiều so với tải 1.3 GB từ GitHub và tiết kiệm ~14 phút build `demucs-rs`).
- Khi thiếu thư mục hoặc bật `-FreshVendor`: tự động `git clone --depth 1` từ GitHub.
- Với `demucs.exe`: ưu tiên copy từ worktree nguồn → nếu thiếu (hoặc `-RebuildDemucsRs`) thì build bằng `cargo build -p demucs-cli --release` → nếu bật `-UseDemucsRsRelease` hoặc không có `cargo` thì tải release `v0.3.4`.

### Bước 3 — Build Rust CLI Stage 2 TinyASR *(trừ khi `-SkipRustBuild`)*
- Kiểm tra `cargo` và `rustc`.
- Biên dịch `tools/tinyasr_cli/Cargo.toml` với cờ `--release --locked` và `$env:RUSTFLAGS = "-C target-cpu=native"` (tự động khôi phục `$env:RUSTFLAGS` gốc trong khối `finally`).
- Chạy `tinyasr_cli.exe --version` để xác nhận binary hoạt động.

### Bước 4 — Thiết lập môi trường ảo Python `.venv` *(trừ khi `-SkipVenv`)*
Script chọn 1 trong 3 nhánh theo thứ tự:
1. **`-ShareVenv` (khi tạo worktree mới & worktree nguồn đã có `.venv`):** Tạo NTFS Junction `.venv` trỏ về `.venv` nguồn (~0.1s, 0 MB).
2. **Có `uv` trên `PATH` (khuyên dùng):**
   - Đặt `UV_CACHE_DIR=<Drive>:\.uv-cache` (hoặc `-UvCacheDir`) và `UV_LINK_MODE=hardlink`.
   - Tạo `.venv` bằng `uv venv --python 3.12 --seed` (cờ `--seed` giữ lại `pip`).
   - Cài `torch==2.6.0+cu124`, `torchaudio==2.6.0+cu124`, `torchvision==0.21.0+cu124`, `sympy==1.13.1` từ index CUDA 12.4 *(bỏ qua nếu bật `-CpuOnly`)*.
   - Cài `requirements.txt` và editable `vendor/ZeroTTS[torch]`.
   - Ghim lại đúng bộ PyTorch CUDA 12.4 (`--reinstall --no-deps`) để phòng `whisperx`/`zerotts` ghi đè bản CPU *(bỏ qua nếu bật `-CpuOnly`)*.
3. **Fallback `pip` (khi chưa cài `uv`):** Tạo `python -m venv`, nâng cấp `pip`, cài các gói tương tự và ghim lại PyTorch CUDA 12.4 bằng `--force-reinstall --no-deps`.

### Bước 5 — Thiết lập Frontend React *(trừ khi `-SkipFrontend`)*
- Nếu chưa có `frontend/node_modules`: chạy `npm ci` (nếu có `package-lock.json`) hoặc `npm install`.
- Nếu chưa có `frontend/dist/index.html` hoặc bật `-RebuildFrontend`: chạy `npm run build`.

### Bước 6 — Tạo `.env` & Kiểm tra môi trường
- Nếu chưa có `.env`, tự động sao chép từ `.env.example` (xem thêm [ENV_CONFIG.md](ENV_CONFIG.md)).
- Chạy `.\.venv\Scripts\python.exe main.py check-env` để xác minh toàn bộ hệ thống sẵn sàng.

---

## 5. Ví dụ sử dụng theo tình huống

### Tạo git worktree mới (độc lập hoàn toàn)
```powershell
# Tự đặt tại ..\long_tieng-my-feature, copy vendor/ & tạo .venv bằng uv hardlink
.\setup_worktree.ps1 -Branch feat/my-feature
```

### Tạo git worktree mới cực nhanh (dùng chung `.venv` qua Junction)
```powershell
# Phù hợp khi chỉ sửa code/UI, không cài thêm hay đổi phiên bản thư viện Python
.\setup_worktree.ps1 -Branch feat/ui-tweak -ShareVenv
```

### Tạo git worktree mới tại đường dẫn và nhánh gốc chỉ định
```powershell
.\setup_worktree.ps1 -Branch feat/my-feature -WorktreePath D:\long_tieng-my-feature -BaseRef feat/demucs-rs
```

### Setup trực tiếp trong worktree hiện tại
```powershell
# Cài đặt đầy đủ mặc định (PyTorch CUDA 12.4, vendor/, Rust CLI, Frontend)
.\setup_worktree.ps1

# Cài đặt chỉ dùng CPU (bỏ qua PyTorch CUDA 12.4, dùng cho máy không có GPU NVIDIA)
.\setup_worktree.ps1 -CpuOnly

# Tải nhanh binary release demucs-rs v0.3.4 (one-shot) thay vì build từ mã nguồn (--mcp daemon)
.\setup_worktree.ps1 -UseDemucsRsRelease

# Ép build lại cả vendor/demucs_rs/demucs.exe từ mã nguồn và giao diện frontend/dist/
.\setup_worktree.ps1 -RebuildDemucsRs -RebuildFrontend
```

### Chạy lại nhanh 1 phần cụ thể
```powershell
# Chỉ build lại Rust CLI tools/tinyasr_cli (bỏ qua Python & Frontend)
.\setup_worktree.ps1 -SkipVenv -SkipFrontend

# Chỉ build lại giao diện Frontend (bỏ qua Python & Rust)
.\setup_worktree.ps1 -SkipVenv -SkipRustBuild -RebuildFrontend
```

---

## 6. Lưu ý & Xử lý sự cố thường gặp

- **Lỗi PowerShell ExecutionPolicy (`cannot be loaded because running scripts is disabled`):**
  Chạy 1 lần cho tài khoản hiện tại hoặc bỏ qua tạm thời trong 1 lệnh:
  ```powershell
  powershell -ExecutionPolicy Bypass -File .\setup_worktree.ps1
  ```
- **Tại sao cache `uv` đặt ở `<Drive>:\.uv-cache`?**
  NTFS hardlink chỉ hoạt động khi nguồn cache và thư mục `.venv` nằm trên **cùng phân vùng ổ đĩa** (ví dụ cùng ổ `D:\`). Nếu đặt cache trên ổ `C:\` còn repo ở ổ `D:\`, `uv` sẽ phải copy vật lý thay vì hardlink.
- **Chạy Web Studio song song trên nhiều worktree:**
  Mặc định `start_web.bat` lắng nghe cổng `8001`. Khi mở thêm worktree thứ hai, truyền biến môi trường `PORT` khác để tránh đụng cổng:
  ```powershell
  $env:PORT=8002; .\start_web.bat
  ```
- **Xóa worktree cũ sau khi merge xong:**
  Nếu worktree dùng `-ShareVenv`, nên gỡ junction `.venv` trước bằng `cmd /c rmdir "<đường_dẫn>\.venv"` (chỉ xóa liên kết, không xóa `.venv` gốc), rồi chạy:
  ```powershell
  git worktree remove "<đường_dẫn_worktree>"
  ```
