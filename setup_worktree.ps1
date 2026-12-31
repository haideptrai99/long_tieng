<#
.SYNOPSIS
    Cài đặt độc lập & đầy đủ toàn bộ môi trường Auto-ViDub (vendor, Rust TinyASR CLI, Python .venv CUDA 12.4, Frontend npm).

.DESCRIPTION
    Không dùng junction dùng chung giữa các worktree để tránh xung đột phiên bản thư viện.
    Script tự động thực hiện từ A -> Z:
    1. Kiểm tra công cụ nền (git, python, ffmpeg, rustc/cargo, node/npm).
    2. Clone `zeroweight-ai/ZeroTTS` và `dkaraush/tinyasr` vào `vendor/`.
    3. Build native Rust CLI `tools/tinyasr_cli/target/release/tinyasr_cli.exe` (0 crate ngoài, --locked, SIMD native).
    4. Tạo `.venv`, cài PyTorch 2.6.0+cu124 (hỗ trợ GTX 1050 Ti sm_61), `requirements.txt` và `vendor/ZeroTTS[torch]`.
    5. Cài độc lập `frontend/node_modules` (`npm ci`) và build `frontend/dist/` (nếu cần).
    6. Tạo `.env` từ `.env.example` (nếu chưa có) và chạy `main.py check-env`.

.EXAMPLE
    .\setup_worktree.ps1
    .\setup_worktree.ps1 -CpuOnly
    .\setup_worktree.ps1 -RebuildFrontend
    .\setup_worktree.ps1 -SkipVenv -SkipFrontend
#>

[CmdletBinding()]
param(
    [switch]$CpuOnly,
    [switch]$SkipVenv,
    [switch]$SkipRustBuild,
    [switch]$SkipFrontend,
    [switch]$RebuildFrontend
)

$ErrorActionPreference = "Stop"
$RepoRoot = (Get-Location).Path

function Write-Step([string]$Msg) {
    Write-Host "`n==> $Msg" -ForegroundColor Cyan
}

function Assert-Command([string]$Name, [string]$Hint) {
    if (-not (Get-Command $Name -ErrorAction SilentlyContinue)) {
        throw "Không tìm thấy '$Name' trên PATH. $Hint"
    }
}

# 1. Kiểm tra công cụ hệ thống
Write-Step "1. Kiểm tra công cụ hệ thống"
Assert-Command "git" "Hãy cài Git for Windows: https://git-scm.com/download/win"
if (-not $SkipVenv) {
    Assert-Command "python" "Hãy cài Python 3.12+: https://www.python.org/downloads/"
}
if (-not (Get-Command "ffmpeg" -ErrorAction SilentlyContinue)) {
    Write-Warning "Không tìm thấy 'ffmpeg' trên PATH. Pipeline cần ffmpeg & ffprobe để chạy."
} else {
    Write-Host "  [OK] ffmpeg sẵn sàng." -ForegroundColor Green
}

# 2. Clone vendor/ độc lập (ZeroTTS + TinyASR)
Write-Step "2. Thiết lập thư mục vendor/ độc lập (ZeroTTS + TinyASR)"
$vendorDir = Join-Path $RepoRoot "vendor"
if (-not (Test-Path $vendorDir)) {
    New-Item -ItemType Directory -Path $vendorDir -Force | Out-Null
}

$zeroTtsDir = Join-Path $vendorDir "ZeroTTS"
if (-not (Test-Path $zeroTtsDir)) {
    Write-Host "  Cloning zeroweight-ai/ZeroTTS -> vendor/ZeroTTS ..." -ForegroundColor Yellow
    git clone --depth 1 https://github.com/zeroweight-ai/ZeroTTS.git $zeroTtsDir
    if ($LASTEXITCODE -ne 0) { throw "Clone ZeroTTS thất bại" }
} else {
    Write-Host "  [OK] vendor/ZeroTTS đã tồn tại." -ForegroundColor Green
}

$tinyAsrDir = Join-Path $vendorDir "tinyasr"
if (-not (Test-Path $tinyAsrDir)) {
    Write-Host "  Cloning dkaraush/tinyasr -> vendor/tinyasr ..." -ForegroundColor Yellow
    git clone --depth 1 https://github.com/dkaraush/tinyasr.git $tinyAsrDir
    if ($LASTEXITCODE -ne 0) { throw "Clone tinyasr thất bại" }
} else {
    Write-Host "  [OK] vendor/tinyasr đã tồn tại." -ForegroundColor Green
}

$demucsRsDir = Join-Path $vendorDir "demucs_rs"
$demucsRsExe = Join-Path $demucsRsDir "demucs.exe"
if (-not (Test-Path $demucsRsExe)) {
    New-Item -ItemType Directory -Path $demucsRsDir -Force | Out-Null
    $demucsRepoDir = Join-Path $vendorDir "demucs-rs"
    if ((-not $SkipRustBuild) -and (Get-Command "cargo" -ErrorAction SilentlyContinue)) {
        Write-Host "  Cloning & building nikhilunni/demucs-rs (main, với --mcp daemon) -> vendor/demucs_rs/demucs.exe ..." -ForegroundColor Yellow
        if (-not (Test-Path $demucsRepoDir)) {
            git clone --depth 1 https://github.com/nikhilunni/demucs-rs.git $demucsRepoDir
            if ($LASTEXITCODE -ne 0) { throw "Clone demucs-rs thất bại" }
        }
        & cargo build -p demucs-cli --release --manifest-path (Join-Path $demucsRepoDir "Cargo.toml")
        if ($LASTEXITCODE -ne 0) { throw "Build demucs-cli thất bại" }
        Copy-Item -Path (Join-Path $demucsRepoDir "target\release\demucs.exe") -Destination $demucsRsExe -Force
        Write-Host "  [OK] Đã build $demucsRsExe (hỗ trợ --mcp daemon)" -ForegroundColor Green
    } else {
        Write-Host "  Downloading nikhilunni/demucs-rs (v0.3.4) -> vendor/demucs_rs/demucs.exe ..." -ForegroundColor Yellow
        $zipPath = Join-Path $demucsRsDir "demucs-win.zip"
        $extractDir = Join-Path $demucsRsDir "_extract"
        Invoke-WebRequest -Uri "https://github.com/nikhilunni/demucs-rs/releases/download/v0.3.4/demucs-x86_64-pc-windows-msvc.zip" -OutFile $zipPath
        Expand-Archive -Path $zipPath -DestinationPath $extractDir -Force
        $foundExe = Get-ChildItem -Path $extractDir -Recurse -Filter "demucs.exe" | Select-Object -First 1
        if (-not $foundExe) { throw "Không tìm thấy demucs.exe trong gói release demucs-rs" }
        Move-Item -Path $foundExe.FullName -Destination $demucsRsExe -Force
        Remove-Item -Path $zipPath, $extractDir -Recurse -Force -ErrorAction SilentlyContinue
        Write-Host "  [OK] Đã tải $demucsRsExe" -ForegroundColor Green
    }
} else {
    Write-Host "  [OK] vendor/demucs_rs/demucs.exe đã tồn tại." -ForegroundColor Green
}

# 3. Build Rust native CLI cho Stage 2 TinyASR (tools/tinyasr_cli)
if (-not $SkipRustBuild) {
    Write-Step "3. Build Rust CLI Stage 2 TinyASR (tools/tinyasr_cli)"
    Assert-Command "cargo" "Hãy cài Rust toolchain (>= 1.85, hỗ trợ edition 2024): https://rustup.rs"
    Assert-Command "rustc" "Hãy cài Rust toolchain (>= 1.85, hỗ trợ edition 2024): https://rustup.rs"

    $rustcVer = (& rustc --version)
    Write-Host "  Toolchain: $rustcVer" -ForegroundColor DarkGray

    $cliManifest = Join-Path $RepoRoot "tools\tinyasr_cli\Cargo.toml"
    $cliExe = Join-Path $RepoRoot "tools\tinyasr_cli\target\release\tinyasr_cli.exe"

    # tinyasr_cli không dùng crate ngoài (chỉ trỏ vào ../../vendor/tinyasr), build --locked & SIMD native
    $env:RUSTFLAGS = "-C target-cpu=native"
    & cargo build --release --locked --manifest-path $cliManifest
    if ($LASTEXITCODE -ne 0) { throw "Build tools/tinyasr_cli thất bại" }

    $cliVer = (& $cliExe --version)
    if ($LASTEXITCODE -ne 0) { throw "Kiểm tra $cliExe --version thất bại" }
    Write-Host "  [OK] $cliVer -> $cliExe" -ForegroundColor Green
}

# 4. Tạo .venv độc lập & cài thư viện Python + ZeroTTS GPU
if (-not $SkipVenv) {
    Write-Step "4. Thiết lập môi trường ảo Python (.venv)"
    $venvPy = Join-Path $RepoRoot ".venv\Scripts\python.exe"
    if (-not (Test-Path $venvPy)) {
        & python -m venv (Join-Path $RepoRoot ".venv")
        if ($LASTEXITCODE -ne 0) { throw "Tạo .venv thất bại" }
    }

    & $venvPy -m pip install --upgrade pip
    if ($LASTEXITCODE -ne 0) { throw "Nâng cấp pip thất bại" }

    if (-not $CpuOnly) {
        Write-Host "  Cài PyTorch 2.6.0+cu124 (hỗ trợ GTX 1050 Ti sm_61 & GPU NVIDIA mới hơn)..." -ForegroundColor Yellow
        & $venvPy -m pip install torch==2.6.0+cu124 torchaudio==2.6.0+cu124 torchvision==0.21.0+cu124 sympy==1.13.1 --index-url https://download.pytorch.org/whl/cu124
        if ($LASTEXITCODE -ne 0) { throw "Cài PyTorch CUDA thất bại" }
    }

    Write-Host "  Cài requirements.txt..." -ForegroundColor Yellow
    & $venvPy -m pip install -r (Join-Path $RepoRoot "requirements.txt")
    if ($LASTEXITCODE -ne 0) { throw "Cài requirements.txt thất bại" }

    Write-Host "  Cài editable vendor/ZeroTTS[torch]..." -ForegroundColor Yellow
    & $venvPy -m pip install -e (Join-Path $RepoRoot "vendor\ZeroTTS[torch]")
    if ($LASTEXITCODE -ne 0) { throw "Cài vendor/ZeroTTS[torch] thất bại" }

    if (-not $CpuOnly) {
        # Bảo vệ đúng torch==2.6.0+cu124 nếu whisperx/zerotts ghi đè bản CPU
        & $venvPy -m pip install torch==2.6.0+cu124 torchaudio==2.6.0+cu124 torchvision==0.21.0+cu124 sympy==1.13.1 --index-url https://download.pytorch.org/whl/cu124 --force-reinstall --no-deps
        if ($LASTEXITCODE -ne 0) { throw "Ghim lại PyTorch CUDA 12.4 thất bại" }
    }
}

# 5. Thiết lập Frontend độc lập (frontend/node_modules & frontend/dist)
if (-not $SkipFrontend) {
    Write-Step "5. Thiết lập Frontend React (frontend/)"
    $frontendDir = Join-Path $RepoRoot "frontend"
    $distIndex = Join-Path $frontendDir "dist\index.html"
    $nodeMods = Join-Path $frontendDir "node_modules"

    if (-not (Get-Command "npm" -ErrorAction SilentlyContinue)) {
        Write-Warning "Không tìm thấy 'npm' trên PATH. Bỏ qua bước cài frontend/node_modules (vẫn chạy được nếu đã có sẵn frontend/dist/)."
    } else {
        Push-Location $frontendDir
        try {
            if (-not (Test-Path $nodeMods)) {
                if (Test-Path "package-lock.json") {
                    Write-Host "  Chạy npm ci (cài độc lập từ package-lock.json)..." -ForegroundColor Yellow
                    & npm ci
                } else {
                    Write-Host "  Chạy npm install..." -ForegroundColor Yellow
                    & npm install
                }
                if ($LASTEXITCODE -ne 0) { throw "Cài frontend/node_modules thất bại" }
            } else {
                Write-Host "  [OK] frontend/node_modules đã tồn tại." -ForegroundColor Green
            }

            if ($RebuildFrontend -or -not (Test-Path $distIndex)) {
                Write-Host "  Build frontend/dist/..." -ForegroundColor Yellow
                & npm run build
                if ($LASTEXITCODE -ne 0) { throw "Build frontend thất bại" }
            } else {
                Write-Host "  [OK] frontend/dist/ đã sẵn sàng (dùng -RebuildFrontend để build lại)." -ForegroundColor Green
            }
        } finally {
            Pop-Location
        }
    }
}

# 6. Tạo .env & kiểm tra môi trường
Write-Step "6. Kiểm tra cấu hình & môi trường"
$envFile = Join-Path $RepoRoot ".env"
$envExample = Join-Path $RepoRoot ".env.example"
if (-not (Test-Path $envFile) -and (Test-Path $envExample)) {
    Copy-Item $envExample $envFile
    Write-Host "  [OK] Đã tạo .env từ .env.example." -ForegroundColor Green
}

$venvPy = Join-Path $RepoRoot ".venv\Scripts\python.exe"
if (Test-Path $venvPy) {
    & $venvPy (Join-Path $RepoRoot "main.py") check-env
    if ($LASTEXITCODE -ne 0) { throw "main.py check-env báo lỗi" }
}

Write-Host "`nHoàn tất setup toàn bộ môi trường Auto-ViDub!" -ForegroundColor Green
