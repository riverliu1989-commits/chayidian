param(
    [string]$InnoSetup,
    [string]$SignThumbprint = $env:CODESIGN_THUMBPRINT,
    [string]$SignPfxPath = $env:CODESIGN_PFX_PATH
)

$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
if (-not $InnoSetup) {
    $InnoSetup = @(
        (Join-Path (Split-Path $root -Parent) 'tools\Inno Setup 6\ISCC.exe'),
        'C:\Program Files (x86)\Inno Setup 6\ISCC.exe',
        'C:\Program Files\Inno Setup 6\ISCC.exe'
    ) | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
}
if (-not $InnoSetup) { throw "Inno Setup (ISCC.exe) not found. Pass -InnoSetup <path>." }

Push-Location -LiteralPath $root
try {
    $version = (python -B -c "from app.version import APP_VERSION; print(APP_VERSION)").Trim()
    $label = (python -B -c "from app.version import APP_VERSION_LABEL; print(APP_VERSION_LABEL)").Trim()
    $appName = python -B -X utf8 -c "import json; from app.version import APP_NAME; print(json.dumps(APP_NAME))" | ConvertFrom-Json
    python -B -X utf8 scripts/check_claim_template_authority.py
    if ($LASTEXITCODE -ne 0) { throw "Claim template authority check failed." }

    $savedTmp = $env:TMP
    $savedTemp = $env:TEMP
    try {
        $testTemp = Join-Path $root 'build\test-temp'
        New-Item -ItemType Directory -Path $testTemp -Force | Out-Null
        $env:TMP = $env:TEMP = $testTemp
        $ErrorActionPreference = 'Continue'
        python -B -X utf8 -m unittest discover -s tests
        $testExit = $LASTEXITCODE
        $ErrorActionPreference = 'Stop'
        if ($testExit -ne 0) { throw "Unit test suite failed." }
    } finally {
        $env:TMP = $savedTmp
        $env:TEMP = $savedTemp
    }

    $ErrorActionPreference = 'Continue'
    python -m PyInstaller --noconfirm --clean --workpath build/windows --distpath dist/windows packaging/travel_assistant.spec
    $pyiExit = $LASTEXITCODE
    $ErrorActionPreference = 'Stop'
    if ($pyiExit -ne 0) { throw "PyInstaller build failed." }

    python -B -X utf8 packaging/ci_smoke_check.py
    if ($LASTEXITCODE -ne 0) { throw "Bundle smoke verification failed." }

    $bundleDirName = python -B -X utf8 -c "import json; from app.version import LEGACY_APP_NAME; print(json.dumps(LEGACY_APP_NAME))" | ConvertFrom-Json
    $source = Join-Path $root (Join-Path 'dist\windows' $bundleDirName)
    $exePath = Join-Path $source "$bundleDirName.exe"
    $savedData = $env:LOCALAPPDATA
    $savedTest = $env:TRAVEL_ASSISTANT_SELFTEST_DIR
    try {
        $env:LOCALAPPDATA = Join-Path $root 'build\self-test-data'
        $env:TRAVEL_ASSISTANT_SELFTEST_DIR = Join-Path $root 'build\ui-self-test'
        foreach ($argument in @('--self-test', '--ui-self-test')) {
            $process = Start-Process -FilePath $exePath -ArgumentList $argument -WindowStyle Hidden -PassThru
            if (-not $process.WaitForExit(90000)) {
                $process.Kill()
                $process.WaitForExit()
                throw "Packaged self-test timed out ($argument)."
            }
            if ($process.ExitCode -ne 0) { throw "Packaged self-test failed ($argument)." }
        }
    } finally {
        $env:LOCALAPPDATA = $savedData
        $env:TRAVEL_ASSISTANT_SELFTEST_DIR = $savedTest
    }

    $codesignHelper = Join-Path $PSScriptRoot 'codesign_helper.py'
    $useCodeSign = (-not [string]::IsNullOrWhiteSpace($SignThumbprint)) -or (-not [string]::IsNullOrWhiteSpace($SignPfxPath))
    if ($useCodeSign) {
        Write-Host "[SIGN] Signing inner executable: $exePath" -ForegroundColor Cyan
        $signArgs = @('-B', '-X', 'utf8', $codesignHelper, 'sign', '--file', $exePath, '--description', $appName)
        if ($SignThumbprint) { $signArgs += @('--thumbprint', $SignThumbprint) }
        else { $signArgs += @('--pfx', $SignPfxPath) }
        $ErrorActionPreference = 'Continue'
        & python @signArgs
        $innerSignExit = $LASTEXITCODE
        $ErrorActionPreference = 'Stop'
        if ($innerSignExit -ne 0) { throw "Inner executable code signing failed." }
    }

    $output = Join-Path $root 'release'
    $isccArgs = @(
        "/DAppName=$appName",
        "/DAppVersion=V$version",
        "/DAppDisplayVersion=$label",
        "/DAppVersionNumeric=$version.0",
        "/DSourceDir=$source",
        "/DOutputDir=$output"
    )
    if ($useCodeSign) {
        $pythonExe = (Get-Command python).Source
        $sigArg = if ($SignThumbprint) { "--thumbprint `"$SignThumbprint`"" } else { "--pfx `"$SignPfxPath`"" }
        $isccArgs += "/DUseCodeSign=1"
        $isccArgs += "/Sbyparam=`"$pythonExe`" -B -X utf8 `"$codesignHelper`" sign --file `$f $sigArg --description `"$appName Setup`""
    }
    $isccArgs += (Join-Path $PSScriptRoot 'travel_assistant.iss')
    & $InnoSetup @isccArgs
    if ($LASTEXITCODE -ne 0) { throw "Inno Setup installer build failed." }

    $setup = Join-Path $output "${appName}_V${version}_Setup.exe"
    $hash = (Get-FileHash -LiteralPath $setup -Algorithm SHA256).Hash
    [System.IO.File]::WriteAllText(
        (Join-Path $output "${appName}_V${version}_SHA256.txt"),
        "$hash  $([IO.Path]::GetFileName($setup))`r`n",
        (New-Object System.Text.UTF8Encoding($false))
    )
    Write-Output $setup
} finally {
    Pop-Location
}
