param(
    [ValidateSet('Prepare', 'Stage', 'Promote', 'Publish')]
    [string]$Mode = 'Prepare',
    [string]$Version = '',
    [switch]$PushTag,
    [string]$NotesFile = '',
    [switch]$DryRun,
    [switch]$AllowUnsigned,
    [switch]$NoOpenPortals,
    [string]$SignThumbprint = $env:CODESIGN_THUMBPRINT,
    [string]$SignPfxPath = $env:CODESIGN_PFX_PATH
)

$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path

Push-Location -LiteralPath $root
try {
    if ($Mode -eq 'Prepare') {
        if ($Version) {
            if ($Version -notmatch '^(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)$') {
                throw "Invalid semantic version '$Version'. Expected X.Y.Z (e.g. 1.3.6)."
            }
            $privateDir = Join-Path (Split-Path $root -Parent) 'publisher_private'
            if (Test-Path -LiteralPath $privateDir) {
                $suppressObj = @{
                    app = 'chayidian'
                    version = $Version
                    ts = [DateTimeOffset]::UtcNow.ToUnixTimeSeconds()
                } | ConvertTo-Json -Compress
                [System.IO.File]::WriteAllText(
                    (Join-Path $privateDir 'version_watcher_suppress.json'),
                    $suppressObj,
                    (New-Object System.Text.UTF8Encoding($false))
                )
            }
            $verParts = $Version.Split('.')
            $label = if ($verParts[2] -eq '0') { "V$($verParts[0]).$($verParts[1])" } else { "V$Version" }

            $verFile = Join-Path $root 'app\version.py'
            $verText = [System.IO.File]::ReadAllText($verFile, [System.Text.Encoding]::UTF8)
            $verText = [regex]::Replace($verText, 'APP_VERSION\s*=\s*"[^"]+"', "APP_VERSION = `"$Version`"")
            [System.IO.File]::WriteAllText($verFile, $verText, (New-Object System.Text.UTF8Encoding($false)))

            $issFile = Join-Path $root 'packaging\travel_assistant.iss'
            $issText = [System.IO.File]::ReadAllText($issFile, [System.Text.Encoding]::UTF8)
            $issText = [regex]::Replace($issText, '#define AppVersion "[^"]+"', "#define AppVersion `"V$Version`"")
            $issText = [regex]::Replace($issText, '#define AppDisplayVersion "[^"]+"', "#define AppDisplayVersion `"$label`"")
            $issText = [regex]::Replace($issText, '#define AppVersionNumeric "[^"]+"', "#define AppVersionNumeric `"$Version.0`"")
            [System.IO.File]::WriteAllText($issFile, $issText, (New-Object System.Text.UTF8Encoding($false)))
            Write-Host "[OK] Updated version metadata to $Version ($label)" -ForegroundColor Cyan
        }

        $currentVersion = (python -B -c "from app.version import APP_VERSION; print(APP_VERSION)").Trim()
        if ($LASTEXITCODE -ne 0) { throw "Failed to read APP_VERSION." }

        Write-Host "[1/3] Running open-source security & privacy gate..." -ForegroundColor Cyan
        $ErrorActionPreference = 'Continue'
        python -B -X utf8 packaging/security_gate.py
        $gateExit = $LASTEXITCODE
        $ErrorActionPreference = 'Stop'
        if ($gateExit -ne 0) { throw "Security & privacy gate failed." }

        Write-Host "[2/3] Running full local verification & installer build..." -ForegroundColor Cyan
        $buildParams = @{}
        if ($SignThumbprint) { $buildParams['SignThumbprint'] = $SignThumbprint }
        if ($SignPfxPath) { $buildParams['SignPfxPath'] = $SignPfxPath }
        & (Join-Path $PSScriptRoot 'build_local.ps1') @buildParams

        if ($PushTag) {
            Write-Host "[3/3] Pushing commit & tag v$currentVersion to trigger CI signing..." -ForegroundColor Cyan
            if (-not (Test-Path -LiteralPath (Join-Path $root '.git'))) {
                throw "Git repository is not initialized yet. Run git init and add remote 'origin' first."
            }
            $ErrorActionPreference = 'Continue'
            git add -A
            git diff --cached --quiet
            $hasChanges = ($LASTEXITCODE -ne 0)
            if ($hasChanges) {
                git commit -m "chore: release v$currentVersion"
                if ($LASTEXITCODE -ne 0) { throw "git commit failed." }
            }
            git push origin main
            if ($LASTEXITCODE -ne 0) { throw "git push origin main failed." }
            git tag "v$currentVersion"
            if ($LASTEXITCODE -ne 0) { throw "git tag v$currentVersion failed." }
            git push origin "v$currentVersion"
            $pushExit = $LASTEXITCODE
            $ErrorActionPreference = 'Stop'
            if ($pushExit -ne 0) { throw "git push origin v$currentVersion failed." }

            Write-Host "`n[NEXT] Wait for GitHub Actions + click Approve in https://app.signpath.io/, download signed Setup.exe into release\, then run:" -ForegroundColor Green
            Write-Host "  .\packaging\release_oneclick.ps1 -Mode Stage" -ForegroundColor Yellow
        } elseif ($SignThumbprint -or $SignPfxPath) {
            Write-Host "`n[OK] Signed local Prepare completed for V$currentVersion. Next run:" -ForegroundColor Green
            Write-Host "  .\packaging\release_oneclick.ps1 -Mode Stage" -ForegroundColor Yellow
        } else {
            Write-Host "`n[OK] Local Prepare completed for V$currentVersion. To push tag and trigger CI signing, re-run with -PushTag." -ForegroundColor Green
        }
    }
    elseif ($Mode -eq 'Stage') {
        $currentVersion = (python -B -c "from app.version import APP_VERSION; print(APP_VERSION)").Trim()
        if ($LASTEXITCODE -ne 0) { throw "Failed to read APP_VERSION." }

        $cmdArgs = @('-B', '-X', 'utf8', 'packaging/publish_cos_release.py', '--stage-only', '--copy-clipboard')
        if ($NotesFile) { $cmdArgs += @('--notes-file', $NotesFile) }
        if ($DryRun) { $cmdArgs += '--dry-run' }
        if ($AllowUnsigned) { $cmdArgs += '--allow-unsigned' }
        if (-not $NoOpenPortals -and -not $DryRun) { $cmdArgs += '--open-portals' }

        $ErrorActionPreference = 'Continue'
        $output = & python @cmdArgs
        $stageExit = $LASTEXITCODE
        $ErrorActionPreference = 'Stop'
        $output | ForEach-Object { Write-Output $_ }
        if ($stageExit -ne 0) { throw "COS stage step failed." }

        Write-Host "`n[STAGED] V$currentVersion uploaded to COS WITHOUT switching download.html or latest.json." -ForegroundColor Yellow
        Write-Host "[CHECKLIST] Paste clipboard form into 360 / Microsoft WDSI (or scan locally). Once green, flip live in 3s with:" -ForegroundColor Green
        Write-Host "  .\packaging\release_oneclick.ps1 -Mode Promote" -ForegroundColor Cyan
    }
    elseif ($Mode -eq 'Promote') {
        $currentVersion = (python -B -c "from app.version import APP_VERSION; print(APP_VERSION)").Trim()
        if ($LASTEXITCODE -ne 0) { throw "Failed to read APP_VERSION." }

        $cmdArgs = @('-B', '-X', 'utf8', 'packaging/publish_cos_release.py', '--promote-only')
        if ($NotesFile) { $cmdArgs += @('--notes-file', $NotesFile) }
        if ($DryRun) { $cmdArgs += '--dry-run' }
        if ($AllowUnsigned) { $cmdArgs += '--allow-unsigned' }

        $ErrorActionPreference = 'Continue'
        $output = & python @cmdArgs
        $promoExit = $LASTEXITCODE
        $ErrorActionPreference = 'Stop'
        $output | ForEach-Object { Write-Output $_ }
        if ($promoExit -ne 0) { throw "COS promote step failed." }

        Write-Host "`n[LIVE] V$currentVersion promoted to latest.json and download.html!" -ForegroundColor Green
        Write-Host "https://fcstudio-chailv-updates-1349434946.cos.ap-guangzhou.myqcloud.com/releases/chayidian/download.html" -ForegroundColor Cyan
    }
    else {
        $currentVersion = (python -B -c "from app.version import APP_VERSION; print(APP_VERSION)").Trim()
        if ($LASTEXITCODE -ne 0) { throw "Failed to read APP_VERSION." }

        $cmdArgs = @('-B', '-X', 'utf8', 'packaging/publish_cos_release.py', '--copy-clipboard')
        if ($NotesFile) { $cmdArgs += @('--notes-file', $NotesFile) }
        if ($DryRun) { $cmdArgs += '--dry-run' }
        if ($AllowUnsigned) { $cmdArgs += '--allow-unsigned' }
        if (-not $NoOpenPortals -and -not $DryRun) { $cmdArgs += '--open-portals' }

        $ErrorActionPreference = 'Continue'
        $output = & python @cmdArgs
        $pubExit = $LASTEXITCODE
        $ErrorActionPreference = 'Stop'
        $output | ForEach-Object { Write-Output $_ }
        if ($pubExit -ne 0) { throw "COS publish step failed." }

        Write-Host "[LIVE] Download Page: https://fcstudio-chailv-updates-1349434946.cos.ap-guangzhou.myqcloud.com/releases/chayidian/download.html" -ForegroundColor Cyan
    }
}
finally {
    Pop-Location
}
