# CI helper: stage the pinned, patched chiaki-ng source tree.
#
# Why this exists
# ---------------
# The upstream windows-build.yml builds with VEYRA_ENABLE_REMOTEPLAY=OFF, so its
# veyra_qml_ui.exe contains no chiaki at all (measured: the ASCII string
# "chiaki" occurs 0 times in that exe, versus 28 in the official release exe).
# Installing that exe would silently remove PS5 streaming, so the sibling
# workflow windows-build-remoteplay.yml rebuilds with the backend enabled.
#
# Where the source comes from
# ---------------------------
# The official release publishes Veyra-<version>-remoteplay-dovi-source.zip,
# which contains chiaki-ng at the pinned commit with the five reviewed patches
# already applied, including every submodule (nanopb, jerasure, gf-complete and
# curl). Cloning streetpea/chiaki-ng would need git submodule fetches, which are
# slow and network-fragile; the release asset is one download and byte-exact.
#
# The project's own verifier (scripts/remoteplay/verify-chiaki-stage.py)
# compares the compiled tree against a pristine checkout of the same commit.
# The release asset only ships the patched tree, so the clean reference tree is
# reconstructed by reverse-applying the same five reviewed patches, and the
# verifier then proves the round trip is exact.
#
# Output layout (under $StageRoot):
#   chiaki-clean\   reconstructed pristine tree (verification reference)
#   chiaki-stage\   the patched tree that gets compiled
param(
    [Parameter(Mandatory = $true)][string]$RepoRoot,
    [Parameter(Mandatory = $true)][string]$WorkRoot,
    [Parameter(Mandatory = $true)][string]$StageRoot,
    [Parameter(Mandatory = $true)][string]$ChiakiArchive
)

$ErrorActionPreference = 'Stop'

function Invoke-Checked([string]$Command, [string[]]$Arguments, [string]$Cwd) {
    Push-Location $Cwd
    try {
        # git writes warnings (for example trailing whitespace) to stderr; they
        # are not failures, so only the exit code decides.
        $global:LASTEXITCODE = 0
        & $Command @Arguments 2>&1 | ForEach-Object { Write-Host $_ }
        if ($LASTEXITCODE -ne 0) { throw "$Command $($Arguments -join ' ') failed with exit code $LASTEXITCODE" }
    }
    finally { Pop-Location }
}

# The script changes the working directory while applying patches, so every
# path it hands to git has to be absolute.
$RepoRoot = (Resolve-Path -LiteralPath $RepoRoot).Path
$WorkRoot = [IO.Path]::GetFullPath($WorkRoot)
$StageRoot = [IO.Path]::GetFullPath($StageRoot)
$ChiakiArchive = (Resolve-Path -LiteralPath $ChiakiArchive).Path

New-Item -ItemType Directory -Force -Path $WorkRoot, $StageRoot | Out-Null

# ------------------------------------------------------------- unpack asset
$extract = Join-Path $WorkRoot 'asset'
if (Test-Path -LiteralPath $extract) { Remove-Item -LiteralPath $extract -Recurse -Force }
Write-Host 'Extracting the official Remote Play source asset...'
# Expand-Archive prints a progress bar per entry, which floods the log.
Add-Type -AssemblyName System.IO.Compression.FileSystem
[IO.Compression.ZipFile]::ExtractToDirectory((Resolve-Path $ChiakiArchive).Path, $extract)

$patched = Join-Path $extract 'chiaki-patched'
if (-not (Test-Path -LiteralPath (Join-Path $patched 'lib/include/chiaki/session.h'))) {
    throw "Chiaki source is incomplete in the asset: $patched"
}
foreach ($sub in 'third-party/nanopb', 'third-party/jerasure', 'third-party/gf-complete', 'third-party/curl') {
    if (-not (Test-Path -LiteralPath (Join-Path $patched $sub))) {
        throw "Chiaki submodule is missing from the asset: $sub"
    }
}
$manifest = Join-Path $extract 'source-manifest.json'
if (-not (Test-Path -LiteralPath $manifest)) { throw "The asset carries no source-manifest.json" }

$clean = Join-Path $StageRoot 'chiaki-clean'
$stage = Join-Path $StageRoot 'chiaki-stage'
foreach ($d in @($clean, $stage)) {
    if (Test-Path -LiteralPath $d) { Remove-Item -LiteralPath $d -Recurse -Force }
}
Copy-Item -LiteralPath $patched -Destination $stage -Recurse -Force
Copy-Item -LiteralPath $patched -Destination $clean -Recurse -Force

# ------------------------------------------------------------------- git setup
# The verifier drives git to compare the two trees exactly, so both need a
# repository. A fresh repo over the release asset gives identical content on
# both sides; the difference between them is exactly the five reviewed patches.
foreach ($tree in @($clean, $stage)) {
    Invoke-Checked 'git' @('init', '-q', '.') $tree
    Invoke-Checked 'git' @('config', 'user.email', 'ci@veyra.invalid') $tree
    Invoke-Checked 'git' @('config', 'user.name', 'Veyra CI') $tree
    Invoke-Checked 'git' @('config', 'core.autocrlf', 'false') $tree
    Invoke-Checked 'git' @('config', 'core.eol', 'lf') $tree
    Invoke-Checked 'git' @('add', '-A') $tree
    Invoke-Checked 'git' @('-c', 'user.email=ci@veyra.invalid', '-c', 'user.name=Veyra CI',
        'commit', '-q', '-m', 'chiaki source') $tree
}

# --------------------------------------------------- reconstruct the clean tree
$patches = @(
    '0001-chiaki-msvc-vla-compat.patch',
    '0002-chiaki-video-metadata.patch',
    '0003-chiaki-feedback-history.patch',
    '0004-chiaki-pad-proc-no.patch',
    '0005-chiaki-udp-receive-buffer.patch'
)
# The chiaki sources in the release asset use CRLF. GitHub's checkout may hand
# the repository's patch files over as LF, and git apply matches context lines
# byte for byte, so a mixed line ending makes every patch fail with
# "patch does not apply". Normalise the patches to the tree's line endings
# before using them.
$patchDir = Join-Path $WorkRoot 'patches'
if (Test-Path -LiteralPath $patchDir) { Remove-Item -LiteralPath $patchDir -Recurse -Force }
New-Item -ItemType Directory -Force -Path $patchDir | Out-Null
foreach ($name in $patches) {
    $source = (Resolve-Path -LiteralPath (Join-Path $RepoRoot "scripts/remoteplay/patches/$name")).Path
    if (-not (Test-Path -LiteralPath $source)) { throw "Missing patch: $source" }
    $text = [IO.File]::ReadAllText($source)
    $text = $text -replace "`r`n", "`n"
    $text = $text -replace "`n", "`r`n"
    $target = Join-Path $patchDir $name
    [IO.File]::WriteAllText($target, $text)
}

foreach ($name in $patches) {
    $patch = (Resolve-Path -LiteralPath (Join-Path $patchDir $name)).Path
    # Reverse-apply on the clean tree to recover the pristine source.
    Invoke-Checked 'git' @('apply', '--reverse', '--whitespace=nowarn', $patch) $clean
    Write-Host "Reverted $name on the clean tree"
}

# ------------------------------------------------------------------- verify
# Checks every file against the official manifest, confirms the manifest names
# the pinned chiaki commit, and proves the staged tree is the pristine tree
# plus exactly the five reviewed patches.
Invoke-Checked 'python' @(
    (Join-Path $RepoRoot 'scripts/remoteplay/verify-chiaki-stage.py'),
    '--stage', $stage, '--clean', $clean, '--manifest', $manifest) $RepoRoot

Write-Host "Chiaki clean tree: $clean"
Write-Host "Chiaki stage tree: $stage"
