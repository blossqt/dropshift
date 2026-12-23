# Dropshift build bootstrap - fetches everything needed to run and build Dropshift.
#
#   powershell -ExecutionPolicy Bypass -File build\bootstrap.ps1 [-Part all|python|components]
#
# Everything heavy lives in %LOCALAPPDATA%\DropshiftBuild so the project folder
# stays small. Delete that folder any time; this script recreates it.
#   venv\        Python venv with PySide6, Pillow, pypdf, pypdfium2, pywin32, PyInstaller
#   components\  ffmpeg\ - bundled into the app beside Dropshift.exe, compiled by build_ffmpeg.sh
#                with the MSYS2 Grabbit's bootstrap.ps1 makes, or copied from Grabbit's components
# The script is idempotent: finished steps are skipped on re-run.

param(
    [ValidateSet('all', 'python', 'components')]
    [string]$Part = 'all'
)

$ErrorActionPreference = 'Continue'
$ProgressPreference = 'SilentlyContinue'

$Cache = Join-Path $env:LOCALAPPDATA 'DropshiftBuild'
$Venv  = Join-Path $Cache 'venv'
$Comp  = Join-Path $Cache 'components'
New-Item -ItemType Directory -Force $Comp | Out-Null

function Fail($msg) { Write-Host "ERROR: $msg" -ForegroundColor Red; exit 1 }

# The FFmpeg in a folder is this repository's build when its BUILD.txt names the script's recipe; a
# folder left from another recipe, or from before there was one, has to be replaced.
function Test-FFmpeg($dir) {
    $script = Join-Path $PSScriptRoot 'build_ffmpeg.sh'
    $recipe = (Select-String -Path $script -Pattern '^recipe=(\d+)' | Select-Object -First 1).Matches[0].Groups[1].Value
    $build = Join-Path $dir 'BUILD.txt'
    if (-not (Test-Path (Join-Path $dir 'ffmpeg.exe')) -or -not (Test-Path $build)) { return $false }
    return [bool]((Get-Content $build -TotalCount 1) -match "recipe $recipe$")
}

# Made beside the old one, which goes only once the new one is there.
function Build-FFmpeg($bash, $dir) {
    $new = "$dir.new"
    $env:MSYSTEM = 'UCRT64'
    $env:CHERE_INVOKING = '1'
    $env:MSYS2_PATH_TYPE = 'minimal'
    Write-Host "build   FFmpeg (about 12 minutes)"
    & $bash -l (Join-Path $PSScriptRoot 'build_ffmpeg.sh') $new | Out-Host
    if ($LASTEXITCODE -ne 0 -or -not (Test-FFmpeg $new)) { Fail 'the FFmpeg build failed' }
    Set-FFmpeg $new $dir
    Remove-Item -Recurse -Force $new
}

function Set-FFmpeg($from, $dir) {
    if (Test-Path $dir) {
        Remove-Item -Recurse -Force $dir -ErrorAction SilentlyContinue
        if (Test-Path $dir) { Fail "$dir is in use. Close what is using it and run this again." }
    }
    Copy-Item -Recurse $from $dir
}

# --------------------------------------------------------------------------- Python
if ($Part -in 'all', 'python') {
    $py = Join-Path $Venv 'Scripts\python.exe'
    if (-not (Test-Path $py)) {
        Write-Host "venv    $Venv"
        & py -3.12 -m venv $Venv
        if ($LASTEXITCODE -ne 0) { Fail 'venv creation failed (needs Python 3.12 via the py launcher)' }
    }
    & $py -m pip install --disable-pip-version-check --upgrade pip | Out-Null
    & $py -m pip install --disable-pip-version-check -r (Join-Path $PSScriptRoot 'requirements.txt')
    if ($LASTEXITCODE -ne 0) { Fail 'pip install failed' }
    Write-Host 'Python venv ready'
}

# --------------------------------------------------------------------------- ffmpeg
if ($Part -in 'all', 'components') {
    $ffDir = Join-Path $Comp 'ffmpeg'
    $grabbit = Join-Path $env:LOCALAPPDATA 'GrabbitBuild'
    $shared = Join-Path $grabbit 'components\ffmpeg'
    if (Test-FFmpeg $ffDir) {
        Write-Host "cached  $ffDir"
    } elseif (Test-FFmpeg $shared) {
        # Grabbit carries the same build.
        Write-Host "reuse   $shared"
        Set-FFmpeg $shared $ffDir
    } else {
        $bash = Join-Path $grabbit 'msys64\usr\bin\bash.exe'
        if (-not (Test-Path $bash)) {
            Fail "FFmpeg is compiled with the MSYS2 in $grabbit\msys64, which is missing. Run build\bootstrap.ps1 -Part msys2 in Grabbit's repository (github.com/blossqt/grabbit) first."
        }
        Build-FFmpeg $bash $ffDir
    }
    Write-Host 'components ready'
}
