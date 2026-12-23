Param(
    [string]$VenvDir = ".venv"
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"
$BlindboxInstallSrc = "i2pchat\blindbox\daemon\install\install.sh"

function Invoke-NativeChecked {
    param(
        [Parameter(Mandatory = $true)][string]$FilePath,
        [Parameter()][string[]]$Arguments = @()
    )
    & $FilePath @Arguments
    if ($LASTEXITCODE -ne 0) {
        $argsText = if ($Arguments.Count -gt 0) { " " + ($Arguments -join " ") } else { "" }
        throw "Command failed with exit code ${LASTEXITCODE}: $FilePath$argsText"
    }
}

function Stop-WISPProcessesLockingDist {
    # Запущенный dist\WISP\*.exe держит _sodium.pyd - Remove-Item падает с PermissionDenied.
    foreach ($procName in @("WISP", "WISP-tui")) {
        Get-Process -Name $procName -ErrorAction SilentlyContinue | ForEach-Object {
            Stop-Process -Id $_.Id -Force -ErrorAction SilentlyContinue
        }
    }
    Start-Sleep -Milliseconds 500
}

function Get-WISPGpgExecutable {
    if ($env:I2PCHAT_GPG_EXE) {
        if (Test-Path -LiteralPath $env:I2PCHAT_GPG_EXE) {
            return (Resolve-Path -LiteralPath $env:I2PCHAT_GPG_EXE).Path
        }
        return $null
    }
    $fromPath = Get-Command gpg -ErrorAction SilentlyContinue
    if ($fromPath) {
        return $fromPath.Source
    }
    $pf86 = ${env:ProgramFiles(x86)}
    foreach ($dir in @(
            (Join-Path $env:ProgramFiles "GnuPG\bin"),
            (Join-Path $pf86 "GnuPG\bin"),
            (Join-Path $env:LOCALAPPDATA "Programs\GnuPG\bin")
        )) {
        $exe = Join-Path $dir "gpg.exe"
        if (Test-Path -LiteralPath $exe) {
            return (Resolve-Path -LiteralPath $exe).Path
        }
    }
    return $null
}

function Remove-PathWithRetry {
    param(
        [Parameter(Mandatory = $true)][string]$Path,
        [int]$Attempts = 6
    )
    if (-not (Test-Path -LiteralPath $Path)) {
        return
    }
    $delayMs = 250
    for ($i = 0; $i -lt $Attempts; $i++) {
        try {
            Remove-Item -LiteralPath $Path -Recurse -Force -ErrorAction Stop
            return
        }
        catch {
            if ($i -eq $Attempts - 1) {
                throw "Cannot remove '$Path' after $Attempts attempts: $($_.Exception.Message)"
            }
            Start-Sleep -Milliseconds $delayMs
            $delayMs = [Math]::Min(2000, $delayMs + 250)
        }
    }
}

# Repo root first: VERSION must be read next to this script, not from $PWD (otherwise zips/exe metadata stay on an old version).
$RepoRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $RepoRoot

$VersionFile = Join-Path $RepoRoot "VERSION"
if (-not (Test-Path -LiteralPath $VersionFile)) {
    throw "VERSION file not found: $VersionFile"
}
$ReleaseVersion = (Get-Content -LiteralPath $VersionFile -Raw).Trim()
if (-not $ReleaseVersion) {
    throw "VERSION file is empty: $VersionFile"
}

# Prefer release-parity 3.14, then 3.13/3.12. Bare py -3 may be 3.15+, which
# breaks PyInstaller 6.19 in uv.lock (KeyError: LOAD_CONST_IMMORTAL).
# Override: $env:I2PCHAT_PYTHON = full path to python.exe
$uvPy = $null
if ($env:I2PCHAT_PYTHON) {
    $uvPy = $env:I2PCHAT_PYTHON
}
else {
    foreach ($minor in @("3.14", "3.13", "3.12")) {
        & py "-$minor" -c "import sys; print(sys.version)" | Out-Null
        if ($LASTEXITCODE -eq 0) {
            $uvPy = $minor
            break
        }
    }
    if (-not $uvPy) {
        & py -3 -c "import sys; print(sys.version)" | Out-Null
        if ($LASTEXITCODE -ne 0) {
            throw "No usable Python 3 found (need 3.12-3.14 for PyInstaller 6.19; install 3.14 recommended)."
        }
        $uvPy = "3"
    }
}

if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    throw "uv is required. Install: https://docs.astral.sh/uv/getting-started/installation/ (e.g. irm https://astral.sh/uv/install.ps1 | iex)"
}

$env:UV_PROJECT_ENVIRONMENT = Join-Path $RepoRoot $VenvDir

function Copy-BundledI2pdFromSource {
    param(
        [Parameter(Mandatory = $true)][string]$SourceDir
    )
    if (-not (Test-Path -LiteralPath $SourceDir)) {
        return $false
    }
    $pairs = @(
        @{ Src = (Join-Path $SourceDir "windows-x64\i2pd.exe"); Dst = "vendor\i2pd\windows-x64\i2pd.exe" }
    )
    $copied = $false
    foreach ($pair in $pairs) {
        if (Test-Path -LiteralPath $pair.Src) {
            New-Item -ItemType Directory -Force -Path (Split-Path -Parent $pair.Dst) | Out-Null
            Copy-Item $pair.Src $pair.Dst -Force
            $copied = $true
        }
    }
    return $copied
}

if ($env:I2PCHAT_OMIT_BUNDLED_I2PD -ne "1" -and -not (Test-Path "vendor\i2pd\windows-x64\i2pd.exe")) {
    Write-Host "==> Checking optional bundled Windows i2pd source"
    if ($env:I2PCHAT_BUNDLED_I2PD_SOURCE_DIR) {
        if (Copy-BundledI2pdFromSource -SourceDir $env:I2PCHAT_BUNDLED_I2PD_SOURCE_DIR) {
            Write-Host "==> Bundled i2pd: STAGED from I2PCHAT_BUNDLED_I2PD_SOURCE_DIR=$($env:I2PCHAT_BUNDLED_I2PD_SOURCE_DIR)"
        }
    }
    elseif (Test-Path "..\i2pchat-bundled-i2pd") {
        if (Copy-BundledI2pdFromSource -SourceDir "..\i2pchat-bundled-i2pd") {
            Write-Host "==> Bundled i2pd: STAGED from sibling repo ..\\i2pchat-bundled-i2pd"
        }
    }
    elseif ($env:I2PCHAT_SKIP_BUNDLED_I2PD_GIT -ne "1") {
        $procGitUrl = [Environment]::GetEnvironmentVariable("I2PCHAT_BUNDLED_I2PD_GIT_URL", "Process")
        $defaultBundledGit = "https://github.com/MetanoicArmor/i2pchat-bundled-i2pd.git"
        $gitUrlToUse = $null
        if ($null -eq $procGitUrl) {
            $gitUrlToUse = $defaultBundledGit
        }
        elseif ($procGitUrl -ne "") {
            $gitUrlToUse = $procGitUrl
        }
        if ($null -ne $gitUrlToUse) {
            $gitExe = Get-Command git -ErrorAction SilentlyContinue
            if ($gitExe) {
                $cacheDir = Join-Path $RepoRoot ".cache\bundled-i2pd-source"
                $parentCache = Split-Path -Parent $cacheDir
                if (-not (Test-Path -LiteralPath $parentCache)) {
                    New-Item -ItemType Directory -Force -Path $parentCache | Out-Null
                }
                if (-not (Test-Path -LiteralPath (Join-Path $cacheDir ".git"))) {
                    Remove-Item -Recurse -Force -Path $cacheDir -ErrorAction SilentlyContinue
                    & git clone --depth=1 $gitUrlToUse $cacheDir 2>$null
                    if ($LASTEXITCODE -ne 0) {
                        Write-Host "==> Bundled i2pd: git clone failed; building without embedded router (see https://github.com/MetanoicArmor/i2pchat-bundled-i2pd )"
                    }
                }
                else {
                    Push-Location $cacheDir
                    try {
                        & git pull --ff-only 2>$null | Out-Null
                    }
                    finally {
                        Pop-Location
                    }
                }
                if (Copy-BundledI2pdFromSource -SourceDir $cacheDir) {
                    Write-Host "==> Bundled i2pd: STAGED from git $gitUrlToUse"
                }
            }
            else {
                Write-Host "==> Bundled i2pd: git not on PATH; cannot clone $gitUrlToUse"
            }
        }
    }
    if (-not (Test-Path "vendor\i2pd\windows-x64\i2pd.exe")) {
        Write-Host "==> Bundled i2pd: NOT FOUND; building without embedded router (optional: https://github.com/MetanoicArmor/i2pchat-bundled-i2pd )"
    }
}

Write-Host "==> uv sync (locked runtime + build group, no dev tools; python=$uvPy)"
Invoke-NativeChecked "uv" @("sync", "--frozen", "--python", $uvPy, "--group", "build", "--no-dev")

$PythonExe = Join-Path $RepoRoot (Join-Path $VenvDir "Scripts\python.exe")
if (-not (Test-Path $PythonExe)) {
    throw "Virtualenv python not found after uv sync: $PythonExe"
}

# PyInstaller 6.19 (uv.lock) does not support CPython 3.15+; 6.21+ does.
& $PythonExe -c "import sys; raise SystemExit(0 if sys.version_info < (3, 15) else 1)"
if ($LASTEXITCODE -ne 0) {
    $ver = & $PythonExe -c "import sys; print('%d.%d' % sys.version_info[:2])"
    throw "venv Python $ver incompatible with PyInstaller 6.19 (KeyError: LOAD_CONST_IMMORTAL). Install Python 3.14 (recommended) or 3.12/3.13, or set I2PCHAT_PYTHON."
}

Write-Host "==> Check PyNaCl (required for secure protocol)"
Invoke-NativeChecked $PythonExe @("-c", "import nacl; from nacl.secret import SecretBox")

Write-Host "==> Syntax check (packages + helper scripts, same scope as Linux/macOS build)"
Invoke-NativeChecked $PythonExe @("-m", "compileall", "i2pchat", "scripts", "make_icon.py")

Write-Host "==> Building bundled libopus"
Invoke-NativeChecked $PythonExe @("scripts/stage_bundled_opus.py")

Write-Host "==> Build GUI WISP.exe using spec file"
Stop-WISPProcessesLockingDist
Remove-PathWithRetry -Path "dist\WISP"
Remove-PathWithRetry -Path "build\WISP"
Invoke-NativeChecked $PythonExe @("-m", "PyInstaller", "--clean", "-y", "WISP.spec")

if ($env:I2PCHAT_OMIT_BUNDLED_I2PD -ne "1") {
    if (Test-Path "vendor\i2pd\windows-x64\i2pd.exe") {
        $BundledRouterDir = "dist\WISP\vendor\i2pd\windows-x64"
        New-Item -ItemType Directory -Force -Path $BundledRouterDir | Out-Null
        Copy-Item "vendor\i2pd\windows-x64\i2pd.exe" "$BundledRouterDir\i2pd.exe"
        Get-ChildItem "vendor\i2pd\windows-x64\*.dll" -ErrorAction SilentlyContinue | ForEach-Object {
            Copy-Item $_.FullName $BundledRouterDir
        }
        if (Test-Path "vendor\i2pd\i2pd.sha256") {
            Copy-Item "vendor\i2pd\i2pd.sha256" (Join-Path (Split-Path -Parent $BundledRouterDir) "i2pd.sha256") -Force
        }
    }
    else {
        Write-Host "==> No local bundled Windows i2pd found (build should clone https://github.com/MetanoicArmor/i2pchat-bundled-i2pd when git is on PATH; else fetch_bundled_i2pd.sh / manual vendor\\i2pd)"
    }
}

Write-Host "==> Build slim TUI-only bundle (WISP-tui.spec, no PyQt6)"
Stop-WISPProcessesLockingDist
Remove-PathWithRetry -Path "dist\WISP-tui"
Remove-PathWithRetry -Path "build\WISP-tui"
Invoke-NativeChecked $PythonExe @("-m", "PyInstaller", "--clean", "-y", "WISP-tui.spec")

Write-Host ""
Write-Host "Done."
Write-Host "GUI binary: dist\\WISP\\WISP.exe"
Write-Host "TUI binary (console): dist\\WISP\\WISP-tui.exe"
Write-Host "Security profile: signed handshake + TOFU (release $ReleaseVersion)"

$ZipFile = "dist\\WISP-windows-x64-v$ReleaseVersion.zip"
if (Test-Path $ZipFile) {
    Remove-Item -Force $ZipFile
}
$ZipStage = "dist\\WISP-windows-x64-v$ReleaseVersion"
if (Test-Path $ZipStage) {
    Remove-Item -Recurse -Force $ZipStage
}
New-Item -ItemType Directory -Path $ZipStage | Out-Null
Copy-Item -Recurse "dist\\WISP" "$ZipStage\\WISP"
if (Test-Path $BlindboxInstallSrc) {
    Copy-Item $BlindboxInstallSrc "$ZipStage\\install.sh"
}
Compress-Archive -Path "$ZipStage\\*" -DestinationPath $ZipFile -CompressionLevel Optimal
Remove-Item -Recurse -Force $ZipStage
Write-Host "Packed: $ZipFile"

# TUI-only zip: same layout (WISP/...) but without GUI exe - for winget/Homebrew-style -tui packages.
$TuiZipFile = "dist\\WISP-windows-tui-x64-v$ReleaseVersion.zip"
if (Test-Path $TuiZipFile) {
    Remove-Item -Force $TuiZipFile
}
$TuiStage = "dist\\WISP-windows-tui-x64-v$ReleaseVersion"
if (Test-Path $TuiStage) {
    Remove-Item -Recurse -Force $TuiStage
}
New-Item -ItemType Directory -Path "$TuiStage\\WISP" | Out-Null
Copy-Item "dist\\WISP-tui\\WISP-tui.exe" "$TuiStage\\WISP\\"
Copy-Item -Recurse "dist\\WISP-tui\\_internal" "$TuiStage\\WISP\\_internal"
if (Test-Path "dist\\WISP-tui\\vendor") {
    Copy-Item -Recurse "dist\\WISP-tui\\vendor" "$TuiStage\\WISP\\vendor"
}
if (Test-Path $BlindboxInstallSrc) {
    Copy-Item $BlindboxInstallSrc "$TuiStage\\install.sh"
}
Compress-Archive -Path "$TuiStage\\*" -DestinationPath $TuiZipFile -CompressionLevel Optimal
Remove-Item -Recurse -Force $TuiStage
Write-Host "Packed (TUI only): $TuiZipFile"

# Second pass: PyInstaller without embedded i2pd - zips for winget / Microsoft validation (no Riskware.I2PD.A).
Write-Host ""
Write-Host '==> Rebuild for winget (I2PCHAT_OMIT_BUNDLED_I2PD=1, no embedded i2pd)'
Stop-WISPProcessesLockingDist
Remove-PathWithRetry -Path "dist\WISP"
Remove-PathWithRetry -Path "dist\WISP-tui"
Remove-PathWithRetry -Path "build\WISP"
Remove-PathWithRetry -Path "build\WISP-tui"
$env:I2PCHAT_OMIT_BUNDLED_I2PD = "1"
try {
    Invoke-NativeChecked $PythonExe @("-m", "PyInstaller", "--clean", "-y", "WISP.spec")
    Invoke-NativeChecked $PythonExe @("-m", "PyInstaller", "--clean", "-y", "WISP-tui.spec")
}
finally {
    Remove-Item Env:\I2PCHAT_OMIT_BUNDLED_I2PD -ErrorAction SilentlyContinue
}

$WingetZipFile = "dist\\WISP-windows-x64-winget-v$ReleaseVersion.zip"
if (Test-Path $WingetZipFile) {
    Remove-Item -Force $WingetZipFile
}
$WingetStage = "dist\\WISP-windows-x64-winget-v$ReleaseVersion"
if (Test-Path $WingetStage) {
    Remove-Item -Recurse -Force $WingetStage
}
New-Item -ItemType Directory -Path $WingetStage | Out-Null
Copy-Item -Recurse "dist\\WISP" "$WingetStage\\WISP"
if (Test-Path $BlindboxInstallSrc) {
    Copy-Item $BlindboxInstallSrc "$WingetStage\\install.sh"
}
Compress-Archive -Path "$WingetStage\\*" -DestinationPath $WingetZipFile -CompressionLevel Optimal
Remove-Item -Recurse -Force $WingetStage
Write-Host "Packed (winget GUI, no bundled i2pd): $WingetZipFile"

$WingetTuiZipFile = "dist\\WISP-windows-tui-x64-winget-v$ReleaseVersion.zip"
if (Test-Path $WingetTuiZipFile) {
    Remove-Item -Force $WingetTuiZipFile
}
$WingetTuiStage = "dist\\WISP-windows-tui-x64-winget-v$ReleaseVersion"
if (Test-Path $WingetTuiStage) {
    Remove-Item -Recurse -Force $WingetTuiStage
}
New-Item -ItemType Directory -Path "$WingetTuiStage\\WISP" | Out-Null
Copy-Item "dist\\WISP-tui\\WISP-tui.exe" "$WingetTuiStage\\WISP\\"
Copy-Item -Recurse "dist\\WISP-tui\\_internal" "$WingetTuiStage\\WISP\\_internal"
if (Test-Path "dist\\WISP-tui\\vendor") {
    Copy-Item -Recurse "dist\\WISP-tui\\vendor" "$WingetTuiStage\\WISP\\vendor"
}
if (Test-Path $BlindboxInstallSrc) {
    Copy-Item $BlindboxInstallSrc "$WingetTuiStage\\install.sh"
}
Compress-Archive -Path "$WingetTuiStage\\*" -DestinationPath $WingetTuiZipFile -CompressionLevel Optimal
Remove-Item -Recurse -Force $WingetTuiStage
Write-Host "Packed (winget TUI, no bundled i2pd): $WingetTuiZipFile"

# Winget pass leaves dist\WISP (and dist\WISP-tui) as PyInstaller output *without* embedded i2pd.
# Release zip WISP-windows-x64-v* was already packed from the earlier full tree. Copy router from
# repo vendor/ back beside the onedirs so local `dist\WISP\WISP.exe` works with bundled backend.
if (Test-Path "vendor\i2pd\windows-x64\i2pd.exe") {
    foreach ($root in @("dist\WISP", "dist\WISP-tui")) {
        if (-not (Test-Path -LiteralPath $root)) {
            continue
        }
        $BundledRouterDir = Join-Path $root "vendor\i2pd\windows-x64"
        New-Item -ItemType Directory -Force -Path $BundledRouterDir | Out-Null
        Copy-Item "vendor\i2pd\windows-x64\i2pd.exe" (Join-Path $BundledRouterDir "i2pd.exe") -Force
        Get-ChildItem "vendor\i2pd\windows-x64\*.dll" -ErrorAction SilentlyContinue | ForEach-Object {
            Copy-Item $_.FullName $BundledRouterDir -Force
        }
        if (Test-Path "vendor\i2pd\i2pd.sha256") {
            Copy-Item "vendor\i2pd\i2pd.sha256" (Join-Path $root "vendor\i2pd\i2pd.sha256") -Force
        }
    }
    Write-Host "==> Restored bundled i2pd beside dist\WISP (and TUI onedir if present) for local runs"
}
else {
    Write-Host '==> No vendor\i2pd\windows-x64\i2pd.exe - dist onedirs stay without embedded router (use system i2pd / full release zip)'
}

$sumGui = (Get-FileHash -Path $ZipFile -Algorithm SHA256).Hash.ToLowerInvariant()
$sumTui = (Get-FileHash -Path $TuiZipFile -Algorithm SHA256).Hash.ToLowerInvariant()
$sumWinget = (Get-FileHash -Path $WingetZipFile -Algorithm SHA256).Hash.ToLowerInvariant()
$sumWingetTui = (Get-FileHash -Path $WingetTuiZipFile -Algorithm SHA256).Hash.ToLowerInvariant()
$nameGui = Split-Path -Path $ZipFile -Leaf
$nameTui = Split-Path -Path $TuiZipFile -Leaf
$nameWinget = Split-Path -Path $WingetZipFile -Leaf
$nameWingetTui = Split-Path -Path $WingetTuiZipFile -Leaf
Set-Content -Path "SHA256SUMS" -Encoding utf8 -Value @(
    "$sumGui  $nameGui",
    "$sumTui  $nameTui",
    "$sumWinget  $nameWinget",
    "$sumWingetTui  $nameWingetTui"
)
Write-Host "Generated: SHA256SUMS (full + winget zips)"
Write-Host ""
Write-Host "==> winget manifest InstallerSha256 (paste into packaging/winget/*/MetanoicArmor.WISP*.installer.yaml)"
Write-Host "  MetanoicArmor.WISP:     $sumWinget"
Write-Host "  MetanoicArmor.WISP.TUI: $sumWingetTui"

if ($env:I2PCHAT_SKIP_GPG_SIGN -eq "1") {
    Write-Warning 'Skipping GPG detached signature (I2PCHAT_SKIP_GPG_SIGN=1)'
}
elseif (-not ($gpgExe = Get-WISPGpgExecutable)) {
    if ($env:I2PCHAT_REQUIRE_GPG -eq "1") {
        throw "gpg is required to create detached release signature (install GnuPG or set I2PCHAT_GPG_EXE to gpg.exe)"
    }
    Write-Warning 'gpg not found; skipping detached signature (install GnuPG, add to PATH, or set I2PCHAT_GPG_EXE; use I2PCHAT_REQUIRE_GPG=1 to enforce)'
}
else {
    $GpgArgs = @("--batch", "--yes", "--armor", "--detach-sign", "--output", "SHA256SUMS.asc")
    if ($env:I2PCHAT_GPG_KEY_ID) {
        $GpgArgs += @("--local-user", $env:I2PCHAT_GPG_KEY_ID)
    }
    $GpgArgs += "SHA256SUMS"
    & $gpgExe @GpgArgs
    if ($LASTEXITCODE -ne 0) {
        if ($env:I2PCHAT_REQUIRE_GPG -eq "1") {
            throw "gpg failed with exit code $LASTEXITCODE in required mode"
        }
        Write-Warning "gpg signing failed; continuing without detached signature"
    }
    else {
        Write-Host "Generated: SHA256SUMS.asc"
    }
}
