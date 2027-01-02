<#
.SYNOPSIS
    Tạo git worktree mới (tùy chọn) và cài đặt độc lập toàn bộ môi trường Auto-ViDub
    (vendor ZeroTTS/TinyASR/Demucs-RS --mcp, Rust CLI, Python .venv CUDA 12.4, Frontend npm).

.DESCRIPTION
    Không dùng junction dùng chung giữa các worktree để tránh xung đột phiên bản thư viện.
    Script hỗ trợ 2 chế độ:
      - Tạo worktree mới & setup tự động từ A -> Z: truyền `-Branch <tên_nhánh>` (tùy chọn `-WorktreePath`, `-BaseRef`).
      - Setup ngay trong worktree hiện tại: chạy trực tiếp `.\setup_worktree.ps1` không cần `-Branch`.

    Các bước tự động:
    1. (Nếu có `-Branch`) Tạo git worktree mới qua `git worktree add` và chuyển mục tiêu setup sang worktree mới.
    2. Kiểm tra công cụ nền (git, python, ffmpeg, rustc/cargo, node/npm).
    3. Thiết lập `vendor/` độc lập:
       - Khi tạo worktree mới (và không bật `-FreshVendor`): tự động copy độc lập toàn bộ `vendor/` (`ZeroTTS`, `tinyasr`, `tinyasr_models`, `demucs_rs`, `demucs-rs`) từ worktree nguồn bằng `robocopy` đa luồng, tự loại trừ thư mục `target/` (~1.2 GB rác build) để tiết kiệm ~14 phút build `demucs-rs` và 1.3 GB tải `tinyasr`.
       - Nếu thiếu thư mục nào (hoặc bật `-FreshVendor`): tự động `git clone` / build / download từ GitHub.
    4. Build native Rust CLI `tools/tinyasr_cli/target/release/tinyasr_cli.exe` (0 crate ngoài, --locked, SIMD native).
    5. Tạo `.venv` độc lập siêu tốc bằng `uv` + NTFS hardlink cache cùng ổ (`<Drive>:\.uv-cache`, tự fallback `pip` nếu chưa cài `uv`), cài PyTorch 2.6.0+cu124 (GTX 1050 Ti sm_61), `requirements.txt` và `vendor/ZeroTTS[torch]`. (Hoặc dùng `-ShareVenv` để junction tức thì 0.1s khi không đổi thư viện Python).
    6. Cài độc lập `frontend/node_modules` (`npm ci`) và build `frontend/dist/` (nếu cần).
    7. Tạo `.env` từ `.env.example` (nếu chưa có) và chạy `main.py check-env`.

.EXAMPLE
    # Tạo worktree mới cho nhánh feat/my-feature (tự đặt tại ..\long_tieng-my-feature), copy vendor/ & dùng uv hardlink
    .\setup_worktree.ps1 -Branch feat/my-feature

.EXAMPLE
    # Tạo worktree mới cực nhanh (0.1s cho .venv bằng junction khi không đổi lib Python)
    .\setup_worktree.ps1 -Branch feat/my-feature -ShareVenv

.EXAMPLE
    # Tạo worktree mới tại đường dẫn chỉ định từ nhánh feat/demucs-rs
    .\setup_worktree.ps1 -Branch feat/my-feature -WorktreePath D:\long_tieng-my-feature -BaseRef feat/demucs-rs

.EXAMPLE
    # Setup trực tiếp trong worktree hiện tại
    # Cài đặt đầy đủ mặc định (PyTorch CUDA 12.4, vendor/, Rust CLI, Frontend)
    .\setup_worktree.ps1
    # Cài đặt chỉ dùng CPU (bỏ qua PyTorch CUDA 12.4, dùng cho máy không có GPU NVIDIA)
    .\setup_worktree.ps1 -CpuOnly
    # Tải nhanh binary release demucs-rs v0.3.4 (one-shot) thay vì build từ mã nguồn (--mcp daemon)
    .\setup_worktree.ps1 -UseDemucsRsRelease
    # Ép build lại cả vendor/demucs_rs/demucs.exe từ mã nguồn và giao diện frontend/dist/
    .\setup_worktree.ps1 -RebuildDemucsRs -RebuildFrontend
#>

[CmdletBinding()]
param(
    [string]$Branch = "",
    [string]$WorktreePath = "",
    [string]$BaseRef = "HEAD",
    [switch]$CpuOnly,
    [switch]$FreshVendor,
    [switch]$ShareVenv,
    [string]$UvCacheDir = "",
    [switch]$SkipVenv,
    [switch]$SkipRustBuild,
    [switch]$RebuildDemucsRs,
    [switch]$UseDemucsRsRelease,
    [switch]$SkipFrontend,
    [switch]$RebuildFrontend
)

$ErrorActionPreference = "Stop"
$SourceRoot = if ($PSScriptRoot) { $PSScriptRoot } else { (Get-Location).Path }
$RepoRoot = $SourceRoot

function Write-Step([string]$Msg) {
    Write-Host "`n==> $Msg" -ForegroundColor Cyan
}

function Assert-Command([string]$Name, [string]$Hint) {
    if (-not (Get-Command $Name -ErrorAction SilentlyContinue)) {
        throw "Không tìm thấy '$Name' trên PATH. $Hint"
    }
}

function Copy-VendorDir([string]$Src, [string]$Dst, [string[]]$ExcludeDirs = @("target")) {
    New-Item -ItemType Directory -Path $Dst -Force | Out-Null
    $roboArgs = @($Src, $Dst, "/E", "/MT:8", "/NFL", "/NDL", "/NJH", "/NJS", "/NC", "/NS", "/NP")
    if ($ExcludeDirs.Count -gt 0) {
        $roboArgs += "/XD"
        $roboArgs += $ExcludeDirs
    }
    & robocopy @roboArgs | Out-Null
    # Robocopy exit codes 0..7 indicate success; >= 8 indicates failure
    if ($LASTEXITCODE -ge 8) {
        throw "Robocopy thất bại (exit=$LASTEXITCODE): $Src -> $Dst"
    }
}

# 0. (Tùy chọn) Tạo git worktree mới nếu người dùng truyền -Branch
if (-not [string]::IsNullOrWhiteSpace($Branch)) {
    Write-Step "0. Tạo git worktree mới cho nhánh '$Branch'"
    Assert-Command "git" "Hãy cài Git for Windows: https://git-scm.com/download/win"

    if ([string]::IsNullOrWhiteSpace($WorktreePath)) {
        $slug = ($Branch -replace '^(feat|fix|chore|refactor|perf)/', '') -replace '[^a-zA-Z0-9._-]+', '-'
        $slug = $slug.Trim('-')
        if ([string]::IsNullOrWhiteSpace($slug)) { $slug = "worktree" }
        $parentDir = Split-Path -Path $SourceRoot -Parent
        $WorktreePath = Join-Path $parentDir "long_tieng-$slug"
    }

    if (Test-Path $WorktreePath) {
        Write-Host "  [OK] Thư mục worktree đã tồn tại: $WorktreePath (sẽ chạy setup trực tiếp bên trong)." -ForegroundColor Yellow
    } else {
        Push-Location $SourceRoot
        try {
            & git show-ref --verify --quiet "refs/heads/$Branch"
            $branchExists = ($LASTEXITCODE -eq 0)
            if ($branchExists) {
                Write-Host "  Nhánh '$Branch' đã tồn tại -> git worktree add `"$WorktreePath`" `"$Branch`"" -ForegroundColor Yellow
                & git worktree add $WorktreePath $Branch
            } else {
                Write-Host "  Tạo nhánh mới '$Branch' từ '$BaseRef' -> git worktree add -b `"$Branch`" `"$WorktreePath`" `"$BaseRef`"" -ForegroundColor Yellow
                & git worktree add -b $Branch $WorktreePath $BaseRef
            }
            if ($LASTEXITCODE -ne 0) { throw "Tạo git worktree thất bại" }
        } finally {
            Pop-Location
        }
        Write-Host "  [OK] Đã tạo worktree mới tại: $WorktreePath" -ForegroundColor Green
    }

    $RepoRoot = (Resolve-Path $WorktreePath).Path
}

Write-Host "Target Worktree: $RepoRoot" -ForegroundColor DarkGray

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

# 2. Thiết lập thư mục vendor/ độc lập (ZeroTTS + TinyASR + Demucs-RS)
Write-Step "2. Thiết lập thư mục vendor/ độc lập (ZeroTTS + TinyASR + Demucs-RS)"
$vendorDir = Join-Path $RepoRoot "vendor"
if (-not (Test-Path $vendorDir)) {
    New-Item -ItemType Directory -Path $vendorDir -Force | Out-Null
}

$canCopyFromSource = ($SourceRoot -ne $RepoRoot) -and (-not $FreshVendor)

# 2a. ZeroTTS
$zeroTtsDir = Join-Path $vendorDir "ZeroTTS"
$srcZeroTts = Join-Path $SourceRoot "vendor\ZeroTTS"
if (-not (Test-Path $zeroTtsDir)) {
    if ($canCopyFromSource -and (Test-Path $srcZeroTts)) {
        Write-Host "  Copying vendor/ZeroTTS từ worktree nguồn..." -ForegroundColor Yellow
        Copy-VendorDir $srcZeroTts $zeroTtsDir
        Write-Host "  [OK] Đã copy độc lập vendor/ZeroTTS." -ForegroundColor Green
    } else {
        Write-Host "  Cloning zeroweight-ai/ZeroTTS -> vendor/ZeroTTS ..." -ForegroundColor Yellow
        git clone --depth 1 https://github.com/zeroweight-ai/ZeroTTS.git $zeroTtsDir
        if ($LASTEXITCODE -ne 0) { throw "Clone ZeroTTS thất bại" }
    }
} else {
    Write-Host "  [OK] vendor/ZeroTTS đã tồn tại." -ForegroundColor Green
}

# 2b. TinyASR + cached models
$tinyAsrDir = Join-Path $vendorDir "tinyasr"
$srcTinyAsr = Join-Path $SourceRoot "vendor\tinyasr"
if (-not (Test-Path $tinyAsrDir)) {
    if ($canCopyFromSource -and (Test-Path $srcTinyAsr)) {
        Write-Host "  Copying vendor/tinyasr từ worktree nguồn (nhanh hơn clone 1.3 GB)..." -ForegroundColor Yellow
        Copy-VendorDir $srcTinyAsr $tinyAsrDir
        Write-Host "  [OK] Đã copy độc lập vendor/tinyasr." -ForegroundColor Green
    } else {
        Write-Host "  Cloning dkaraush/tinyasr -> vendor/tinyasr ..." -ForegroundColor Yellow
        git clone --depth 1 https://github.com/dkaraush/tinyasr.git $tinyAsrDir
        if ($LASTEXITCODE -ne 0) { throw "Clone tinyasr thất bại" }
    }
} else {
    Write-Host "  [OK] vendor/tinyasr đã tồn tại." -ForegroundColor Green
}

$srcTinyModels = Join-Path $SourceRoot "vendor\tinyasr_models"
$dstTinyModels = Join-Path $vendorDir "tinyasr_models"
if ($canCopyFromSource -and (Test-Path $srcTinyModels) -and (-not (Test-Path $dstTinyModels))) {
    Write-Host "  Copying vendor/tinyasr_models từ worktree nguồn..." -ForegroundColor Yellow
    Copy-VendorDir $srcTinyModels $dstTinyModels
    Write-Host "  [OK] Đã copy độc lập vendor/tinyasr_models." -ForegroundColor Green
}

# 2c. Demucs-RS source (loại trừ target/ ~1.2 GB) & binary demucs.exe (--mcp daemon)
$demucsRepoDir = Join-Path $vendorDir "demucs-rs"
$srcDemucsRepo = Join-Path $SourceRoot "vendor\demucs-rs"
if ($canCopyFromSource -and (Test-Path $srcDemucsRepo) -and (-not (Test-Path $demucsRepoDir))) {
    Write-Host "  Copying vendor/demucs-rs (source only, loại trừ target/)..." -ForegroundColor Yellow
    Copy-VendorDir $srcDemucsRepo $demucsRepoDir @("target")
    Write-Host "  [OK] Đã copy độc lập source vendor/demucs-rs." -ForegroundColor Green
}

$demucsRsDir = Join-Path $vendorDir "demucs_rs"
$demucsRsExe = Join-Path $demucsRsDir "demucs.exe"
$srcDemucsRsExe = Join-Path $SourceRoot "vendor\demucs_rs\demucs.exe"

if ($RebuildDemucsRs -or (-not (Test-Path $demucsRsExe))) {
    New-Item -ItemType Directory -Path $demucsRsDir -Force | Out-Null

    if ((-not $RebuildDemucsRs) -and (-not $UseDemucsRsRelease) -and $canCopyFromSource -and (Test-Path $srcDemucsRsExe)) {
        Write-Host "  Copying vendor/demucs_rs/demucs.exe từ worktree nguồn (tránh build lại ~14p)..." -ForegroundColor Yellow
        Copy-Item -Path $srcDemucsRsExe -Destination $demucsRsExe -Force
        Write-Host "  [OK] Đã copy độc lập $demucsRsExe" -ForegroundColor Green
    } elseif ((-not $UseDemucsRsRelease) -and (-not $SkipRustBuild) -and (Get-Command "cargo" -ErrorAction SilentlyContinue)) {
        Write-Host "  Cloning & building nikhilunni/demucs-rs (main, có --mcp daemon) -> vendor/demucs_rs/demucs.exe ..." -ForegroundColor Yellow
        if (-not (Test-Path $demucsRepoDir)) {
            git clone --depth 1 https://github.com/nikhilunni/demucs-rs.git $demucsRepoDir
            if ($LASTEXITCODE -ne 0) { throw "Clone demucs-rs thất bại" }
        }
        & cargo build -p demucs-cli --release --manifest-path (Join-Path $demucsRepoDir "Cargo.toml")
        if ($LASTEXITCODE -ne 0) { throw "Build demucs-cli thất bại" }
        Copy-Item -Path (Join-Path $demucsRepoDir "target\release\demucs.exe") -Destination $demucsRsExe -Force
        Write-Host "  [OK] Đã build $demucsRsExe (hỗ trợ --mcp daemon)" -ForegroundColor Green
    } else {
        Write-Host "  Downloading nikhilunni/demucs-rs (v0.3.4 one-shot) -> vendor/demucs_rs/demucs.exe ..." -ForegroundColor Yellow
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
    $oldRustFlags = $env:RUSTFLAGS
    try {
        $env:RUSTFLAGS = "-C target-cpu=native"
        & cargo build --release --locked --manifest-path $cliManifest
        if ($LASTEXITCODE -ne 0) { throw "Build tools/tinyasr_cli thất bại" }
    } finally {
        if ($null -eq $oldRustFlags) {
            Remove-Item Env:RUSTFLAGS -ErrorAction SilentlyContinue
        } else {
            $env:RUSTFLAGS = $oldRustFlags
        }
    }

    $cliVer = (& $cliExe --version)
    if ($LASTEXITCODE -ne 0) { throw "Kiểm tra $cliExe --version thất bại" }
    Write-Host "  [OK] $cliVer -> $cliExe" -ForegroundColor Green
}

# 4. Tạo .venv độc lập (ưu tiên uv + NTFS hardlink cache cùng ổ; hỗ trợ -ShareVenv junction 0.1s; fallback pip)
if (-not $SkipVenv) {
    Write-Step "4. Thiết lập môi trường ảo Python (.venv)"
    $venvDir = Join-Path $RepoRoot ".venv"
    $venvPy = Join-Path $venvDir "Scripts\python.exe"
    $srcVenvDir = Join-Path $SourceRoot ".venv"

    if ($ShareVenv -and ($SourceRoot -ne $RepoRoot) -and (Test-Path $srcVenvDir) -and (-not (Test-Path $venvDir))) {
        Write-Host "  Tạo NTFS Junction .venv -> $srcVenvDir (0.1s, 0 MB)..." -ForegroundColor Yellow
        New-Item -ItemType Junction -Path $venvDir -Target $srcVenvDir | Out-Null
        Write-Host "  [OK] Đã liên kết .venv (dùng chung với worktree nguồn)." -ForegroundColor Green
    } elseif (Get-Command "uv" -ErrorAction SilentlyContinue) {
        $driveRoot = [System.IO.Path]::GetPathRoot($RepoRoot)
        $resolvedUvCache = if ([string]::IsNullOrWhiteSpace($UvCacheDir)) {
            Join-Path $driveRoot ".uv-cache"
        } else {
            $UvCacheDir
        }
        Write-Host "  Dùng uv + NTFS hardlink cache cùng ổ ($resolvedUvCache) -> .venv độc lập siêu tốc..." -ForegroundColor Green

        $oldUvCache = $env:UV_CACHE_DIR
        $oldUvLink = $env:UV_LINK_MODE
        try {
            $env:UV_CACHE_DIR = $resolvedUvCache
            $env:UV_LINK_MODE = "hardlink"

            if (-not (Test-Path $venvPy)) {
                & uv venv $venvDir --python 3.12 --seed
                if ($LASTEXITCODE -ne 0) { throw "uv venv thất bại" }
            }

            if (-not $CpuOnly) {
                Write-Host "  [uv] Cài PyTorch 2.6.0+cu124 (GTX 1050 Ti sm_61 & GPU NVIDIA)..." -ForegroundColor Yellow
                & uv pip install --python $venvPy torch==2.6.0+cu124 torchaudio==2.6.0+cu124 torchvision==0.21.0+cu124 sympy==1.13.1 --index-url https://download.pytorch.org/whl/cu124
                if ($LASTEXITCODE -ne 0) { throw "uv cài PyTorch CUDA thất bại" }
            }

            Write-Host "  [uv] Cài requirements.txt..." -ForegroundColor Yellow
            & uv pip install --python $venvPy -r (Join-Path $RepoRoot "requirements.txt")
            if ($LASTEXITCODE -ne 0) { throw "uv cài requirements.txt thất bại" }

            Write-Host "  [uv] Cài editable vendor/ZeroTTS[torch]..." -ForegroundColor Yellow
            & uv pip install --python $venvPy -e (Join-Path $RepoRoot "vendor\ZeroTTS[torch]")
            if ($LASTEXITCODE -ne 0) { throw "uv cài vendor/ZeroTTS[torch] thất bại" }

            if (-not $CpuOnly) {
                # Bảo vệ đúng torch==2.6.0+cu124 nếu whisperx/zerotts ghi đè bản CPU
                & uv pip install --python $venvPy torch==2.6.0+cu124 torchaudio==2.6.0+cu124 torchvision==0.21.0+cu124 sympy==1.13.1 --index-url https://download.pytorch.org/whl/cu124 --reinstall --no-deps
                if ($LASTEXITCODE -ne 0) { throw "uv ghim lại PyTorch CUDA 12.4 thất bại" }
            }
        } finally {
            if ($null -eq $oldUvCache) { Remove-Item Env:UV_CACHE_DIR -ErrorAction SilentlyContinue } else { $env:UV_CACHE_DIR = $oldUvCache }
            if ($null -eq $oldUvLink) { Remove-Item Env:UV_LINK_MODE -ErrorAction SilentlyContinue } else { $env:UV_LINK_MODE = $oldUvLink }
        }
    } else {
        Write-Host "  Không tìm thấy 'uv' trên PATH -> fallback dùng python -m venv & pip..." -ForegroundColor DarkYellow
        if (-not (Test-Path $venvPy)) {
            & python -m venv $venvDir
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

Write-Host "`nHoàn tất setup toàn bộ môi trường Auto-ViDub tại: $RepoRoot" -ForegroundColor Green
