# Parse every run: block of the workflow as PowerShell and report syntax errors.
#
# A hand written workflow once carried a broken script block; GitHub accepted
# the file and the build ran, but the step failed for an unrelated reason and
# the real mistake was easy to miss. This check fails the build early.
param(
    [string]$Workflow = ''
)
if (-not $Workflow) {
    $repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
    $Workflow = Join-Path $repo '.github\workflows\windows-build-remoteplay.yml'
}
$ErrorActionPreference = 'Stop'

$lines = Get-Content -LiteralPath $Workflow
$blocks = @()
$current = $null
foreach ($line in $lines) {
    if ($line -match '^\s*run:\s*\|\s*$') {
        $current = [System.Collections.Generic.List[string]]::new()
        $blocks += ,$current
        continue
    }
    if ($null -ne $current) {
        if ($line -match '^\s*$') { $current.Add(''); continue }
        $indent = $line.Length - $line.TrimStart().Length
        if ($indent -le 8) { $current = $null; continue }   # back to step level
        $current.Add($line.Substring(10))
    }
}
Write-Host "Found $($blocks.Count) run blocks."
$failed = $false
for ($i = 0; $i -lt $blocks.Count; $i++) {
    $code = ($blocks[$i] -join "`n")
    $tokens = $null
    $errors = $null
    [void][System.Management.Automation.Language.Parser]::ParseInput($code, [ref]$tokens, [ref]$errors)
    if ($errors -and $errors.Count -gt 0) {
        $failed = $true
        Write-Host "  block $($i + 1): $($errors.Count) syntax error(s)"
        foreach ($e in $errors | Select-Object -First 5) {
            Write-Host "     line $($e.Extent.StartLineNumber): $($e.Message)"
            Write-Host "       > $($e.Extent.Text)"
        }
    }
    else {
        Write-Host "  block $($i + 1): OK"
    }
}
if ($failed) { exit 1 }
Write-Host 'All run blocks parse as PowerShell.'
