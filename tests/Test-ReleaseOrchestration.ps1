# Execute the real entry point in a disposable repository with fake tool/signature providers.
$ErrorActionPreference = 'Stop'
$sourceRoot = (Resolve-Path "$PSScriptRoot\..").Path
. "$sourceRoot\scripts\release_helpers.ps1"
$fixture = Join-Path ([IO.Path]::GetTempPath()) ('stepwise-orchestration-' + [guid]::NewGuid().ToString('N'))
$originalLocation = Get-Location
$script:checks = 0
$global:fixtureSignCalls = @()
$global:fixtureFailInstaller = $false
$global:fixtureFailSigner = $false
$global:fixtureFailInnerSigner = $false
$global:fixtureCorruptInnerSig = $false
$global:fixtureSkipInnerSign = $false
function Assert-True($Condition, [string]$Message) { if (-not $Condition) { throw $Message }; $script:checks++ }
$realSetupIss = [IO.File]::ReadAllText("$sourceRoot\installer\setup.iss")
Assert-True ($realSetupIss -match '(?m)^SignTool=\{#MySignToolName\}\s*$') 'setup.iss must configure SignTool={#MySignToolName} so inner Setup.e32/.tmp is signed.'
Assert-True ($realSetupIss -match '(?m)^SignToolRetryCount=0\s*$') 'setup.iss must set SignToolRetryCount=0 so failed signing does not repeat smartcard prompts.'
Assert-True ($realSetupIss -match '(?m)^SignedUninstaller=yes\s*$') 'setup.iss must enable SignedUninstaller=yes so temporary setup and uninstaller binaries are signed.'
Assert-True ($realSetupIss -match '(?m)^SignedUninstallerDir=\{#MySignedUninstallerDir\}\s*$') 'setup.iss must isolate SignedUninstallerDir outside the staging artifacts directory.'
function git {
    if ($args[0] -eq 'rev-parse') { $global:LASTEXITCODE = 0; return 'fixture-commit' }
    if ($args[0] -eq 'status') { $global:LASTEXITCODE = 0; return }
    throw 'Unexpected Git command in fixture.'
}
function Get-Item {
    param([string]$Path, [string]$LiteralPath, [object]$ErrorAction)
    if ($Path -like 'Cert:*') {
        return [pscustomobject]@{ HasPrivateKey=$true; NotAfter=(Get-Date).AddDays(1); Subject='Fixture signer' }
    }
    Microsoft.PowerShell.Management\Get-Item @PSBoundParameters
}
function Get-AuthenticodeSignature([string]$LiteralPath) {
    [pscustomobject]@{ Status=$(if ([IO.File]::ReadAllText($LiteralPath).EndsWith('|signed')) { 'Valid' } else { 'NotSigned' });
        SignerCertificate=[pscustomobject]@{ Thumbprint='fixture-thumbprint' };
        TimeStamperCertificate=[pscustomobject]@{ Subject='Fixture timestamp' } }
}
try {
    foreach ($directory in @('scripts','installer','release','build\unsigned\run\dist\Stepwise')) {
        [IO.Directory]::CreateDirectory((Join-Path $fixture $directory)) | Out-Null
    }
    foreach ($name in @('sign.ps1','release_helpers.ps1')) { Copy-Item -LiteralPath "$sourceRoot\scripts\$name" -Destination "$fixture\scripts\$name" }
    [IO.File]::WriteAllText("$fixture\pyproject.toml", 'version = "9.9.9"')
    [IO.File]::WriteAllText("$fixture\installer\setup.iss", 'Fixture compiler does not read Inno source.')
    [IO.File]::WriteAllText("$fixture\release\old-official.exe", 'protected old release')
    [IO.File]::WriteAllText("$fixture\release\build-manifest.json", 'protected old metadata')
    $build = "$fixture\build\unsigned\run"
    [IO.File]::WriteAllText("$build\dist\Stepwise\Stepwise.exe", 'fixture unsigned app')
    [IO.File]::WriteAllText("$build\test-results.txt", 'fixture test success evidence; not actual application tests')
    Write-ReleaseJson "$build\build-input.json" ([ordered]@{
        product_id='App06_Stepwise'; version='9.9.9'; git_commit='fixture-commit'; source_dirty=$false
        built_at_utc='fixture-time'; bundle=@(Get-BundleInventory "$build\dist\Stepwise")
        tests_passed=$true; test_commands=@('fixture mocks'); test_results_sha256=(Get-FileHash "$build\test-results.txt").Hash.ToLowerInvariant()
    })
    $signer = @'
$path = $args[-1]
if ('/sm' -in $args -or '/debug' -notin $args -or '/v' -notin $args) { throw 'Incorrect signing diagnostics/store options.' }
$storeIndex = [Array]::IndexOf($args, '/s')
if ($storeIndex -lt 0 -or $args[$storeIndex + 1] -ne 'My') { throw 'Expected explicit user My store.' }
$leaf = Split-Path -Leaf $path
$global:fixtureSignCalls += $leaf
if ($global:fixtureFailSigner) { $global:LASTEXITCODE = 1; return }
if ($global:fixtureFailInnerSigner -and $leaf -like 'uninst*.e32*') { $global:LASTEXITCODE = 5; return }
if ($global:fixtureCorruptInnerSig -and $leaf -like 'uninst*.e32*') { $global:LASTEXITCODE = 0; return }
[IO.File]::AppendAllText($path, '|signed')
$global:LASTEXITCODE = 0
'@
    [IO.File]::WriteAllText("$fixture\signer.ps1", $signer)
    $compiler = @'
if ($global:fixtureFailInstaller) { $global:LASTEXITCODE = 1; return }
$output = ($args | Where-Object { $_ -like '/DMyAppOutputDir=*' }).Substring(17)
$source = ($args | Where-Object { $_ -like '/DMyAppSourceDir=*' }).Substring(17)
$signToolDef = @($args | Where-Object { $_ -like '/DMySignToolName=*' })
$uninstDirDef = @($args | Where-Object { $_ -like '/DMySignedUninstallerDir=*' })
$signSwitch = @($args | Where-Object { $_ -like '/Sstepwise_sign=*' })
if ($signToolDef.Count -ne 1 -or $signToolDef[0] -ne '/DMySignToolName=stepwise_sign') { throw 'Missing /DMySignToolName=stepwise_sign for ISCC inline signing.' }
if ($uninstDirDef.Count -ne 1) { throw 'Missing /DMySignedUninstallerDir for ISCC uninstaller cache isolation.' }
if ($signSwitch.Count -ne 1) { throw 'Missing /Sstepwise_sign= switch for ISCC inline signing.' }
$signCmd = $signSwitch[0].Substring('/Sstepwise_sign='.Length)
foreach ($required in @('-NoProfile', '-ExecutionPolicy Bypass', '-File', '-Target $f')) {
    if ($signCmd -notlike "*$required*") { throw "ISCC /S command missing required token: $required" }
}
if ($signCmd -like '*/sm*') { throw 'ISCC /S command must not use machine store /sm.' }
if (-not ([IO.File]::ReadAllText((Join-Path $source 'Stepwise.exe'))).EndsWith('|signed')) { throw 'Installer input was not signed first.' }
$uninstDir = $uninstDirDef[0].Substring('/DMySignedUninstallerDir='.Length)
$quotedMatches = [regex]::Matches($signCmd, '\$q([^$]+)\$q')
if ($quotedMatches.Count -lt 2) { throw 'Could not parse PowerShell executable and wrapper path from ISCC /S command.' }
$wrapperScript = $quotedMatches[1].Groups[1].Value
if (-not (Test-Path -LiteralPath $wrapperScript -PathType Leaf)) { throw "Generated inline signing wrapper not found: $wrapperScript" }
# Simulate Inno Setup 6 inline signing of Setup.e32 (inner %TEMP% .tmp + uninstaller) and outer Setup EXE
if (-not $global:fixtureSkipInnerSign) {
    $innerStub = Join-Path $uninstDir 'uninst.e32.tmp'
    [IO.File]::WriteAllText($innerStub, 'fixture unsigned inner setup.e32')
    try {
        & $wrapperScript -Target $innerStub
    } catch {
        $global:LASTEXITCODE = 2
        return
    }
    if ($LASTEXITCODE -ne 0) { $global:LASTEXITCODE = $LASTEXITCODE; return }
    # Real Inno Setup 6.7.3 deletes uninst.e32.tmp after embedding it into Setup.exe
    Remove-Item -LiteralPath $innerStub -Force
}
$installerOut = Join-Path $output 'App06_Stepwise_Setup_v9.9.9.exe'
[IO.File]::WriteAllText($installerOut, 'fixture unsigned installer')
try {
    & $wrapperScript -Target $installerOut
} catch {
    $global:LASTEXITCODE = 2
    return
}
if ($LASTEXITCODE -ne 0) { $global:LASTEXITCODE = 2; return }
$global:LASTEXITCODE = 0
'@
    [IO.File]::WriteAllText("$fixture\compiler.ps1", $compiler)
    $release = "$fixture\release"
    $beforeFailure = @(Get-BundleInventory $release)
    # Failure tests run while release\ has no 9.9.9 artifacts yet
    $global:fixtureFailSigner = $true
    $failed = $false
    try { & "$fixture\scripts\sign.ps1" -BuildRoot $build -SignToolPath "$fixture\signer.ps1" -CertificateThumbprint 'fixture-thumbprint' -InnoCompilerPath "$fixture\compiler.ps1" }
    catch { $failed = $_.Exception.Message -like '*Official release files were not changed*Diagnose*' }
    Assert-True $failed 'Signer failure did not supply actionable diagnostics.'
    Assert-BundleInventory $release $beforeFailure
    $script:checks++
    Assert-True ([IO.File]::ReadAllText("$build\dist\Stepwise\Stepwise.exe") -eq 'fixture unsigned app') 'Signing failure modified unsigned input.'
    $global:fixtureFailSigner = $false
    $global:fixtureFailInstaller = $true
    $failed = $false
    try { & "$fixture\scripts\sign.ps1" -BuildRoot $build -SignToolPath "$fixture\signer.ps1" -CertificateThumbprint 'fixture-thumbprint' -InnoCompilerPath "$fixture\compiler.ps1" } catch { $failed = $true }
    Assert-True $failed 'Compiler failure not propagated.'
    Assert-BundleInventory $release $beforeFailure
    $script:checks++
    $global:fixtureFailInstaller = $false
    $global:fixtureFailInnerSigner = $true
    $failed = $false
    try { & "$fixture\scripts\sign.ps1" -BuildRoot $build -SignToolPath "$fixture\signer.ps1" -CertificateThumbprint 'fixture-thumbprint' -InnoCompilerPath "$fixture\compiler.ps1" }
    catch { $failed = $_.Exception.Message -like '*exit 5*Official release files were not changed*Diagnose*' }
    Assert-True $failed 'Inner ISCC signing failure did not propagate wrapper exit code and actionable diagnostics.'
    Assert-BundleInventory $release $beforeFailure
    $script:checks++
    $global:fixtureFailInnerSigner = $false
    # Verify real out-of-process powershell.exe -File exit code propagation and UTF-8 BOM on the generated wrapper
    $latestWrapper = @(Get-ChildItem -LiteralPath "$fixture\build\release-staging" -Recurse -File -Filter 'inno-sign-wrapper.ps1' | Sort-Object LastWriteTimeUtc -Descending | Select-Object -First 1)
    Assert-True ($latestWrapper.Count -eq 1) 'Expected generated inno-sign-wrapper.ps1 for out-of-process check.'
    $wrapperBytes = [IO.File]::ReadAllBytes($latestWrapper[0].FullName)
    Assert-True ($wrapperBytes.Length -ge 3 -and $wrapperBytes[0] -eq 0xEF -and $wrapperBytes[1] -eq 0xBB -and $wrapperBytes[2] -eq 0xBF) 'Generated wrapper must use UTF-8 BOM for PowerShell 5.1 non-ASCII path safety.'
    $failChildSigner = "$fixture\fail-child-signer.ps1"
    [IO.File]::WriteAllText($failChildSigner, "exit 7`r`n")
    $childWrapperCopy = "$fixture\child-wrapper-check.ps1"
    $wrapperText = [IO.File]::ReadAllText($latestWrapper[0].FullName)
    [IO.File]::WriteAllText($childWrapperCopy, $wrapperText.Replace("$fixture\signer.ps1", $failChildSigner), (New-Object Text.UTF8Encoding($true)))
    $childDummy = "$fixture\child-dummy.tmp"
    [IO.File]::WriteAllText($childDummy, 'unsigned')
    $psExe = Join-Path $PSHOME 'powershell.exe'
    if (-not (Test-Path -LiteralPath $psExe -PathType Leaf)) { $psExe = Join-Path $PSHOME 'pwsh.exe' }
    & $psExe -NoProfile -ExecutionPolicy Bypass -File $childWrapperCopy -Target $childDummy | Out-Null
    Assert-True ($LASTEXITCODE -eq 7) "Out-of-process wrapper did not propagate signer exit code 7 (got $LASTEXITCODE)."
    $global:fixtureCorruptInnerSig = $true
    $failed = $false
    try { & "$fixture\scripts\sign.ps1" -BuildRoot $build -SignToolPath "$fixture\signer.ps1" -CertificateThumbprint 'fixture-thumbprint' -InnoCompilerPath "$fixture\compiler.ps1" }
    catch { $failed = $_.Exception.Message -like '*Official release files were not changed*Diagnose*' }
    Assert-True $failed 'Invalid inner Setup.e32 signature was not rejected by inline wrapper verification.'
    Assert-BundleInventory $release $beforeFailure
    $script:checks++
    $global:fixtureCorruptInnerSig = $false
    $global:fixtureSkipInnerSign = $true
    $failed = $false
    try { & "$fixture\scripts\sign.ps1" -BuildRoot $build -SignToolPath "$fixture\signer.ps1" -CertificateThumbprint 'fixture-thumbprint' -InnoCompilerPath "$fixture\compiler.ps1" }
    catch { $failed = $_.Exception.Message -like '*Inline Inno Setup signing verification incomplete*' }
    Assert-True $failed 'Missing inner Setup.e32 verification log entry was not rejected.'
    Assert-BundleInventory $release $beforeFailure
    $script:checks++
    $global:fixtureSkipInnerSign = $false
    # Partial existing-version conflict must fail fast before any signing call
    [IO.File]::WriteAllText("$release\SHA256SUMS.v9.9.9.txt", 'partial leftover')
    $callsBeforePartial = $global:fixtureSignCalls.Count
    $failed = $false
    try { & "$fixture\scripts\sign.ps1" -BuildRoot $build -SignToolPath "$fixture\signer.ps1" -CertificateThumbprint 'fixture-thumbprint' -InnoCompilerPath "$fixture\compiler.ps1" }
    catch { $failed = $_.Exception.Message -like '*Existing local release artifacts for 9.9.9 already exist*SHA256SUMS.v9.9.9.txt*' }
    Assert-True $failed 'Partial existing-version release conflict was not rejected before signing.'
    Assert-True ($global:fixtureSignCalls.Count -eq $callsBeforePartial) 'Signing was invoked despite partial existing-version conflict.'
    Remove-Item -LiteralPath "$release\SHA256SUMS.v9.9.9.txt" -Force
    # Clean happy-path 3-stage signing and promotion
    $global:fixtureSignCalls = @()
    & "$fixture\scripts\sign.ps1" -BuildRoot $build -SignToolPath "$fixture\signer.ps1" -CertificateThumbprint 'fixture-thumbprint' -InnoCompilerPath "$fixture\compiler.ps1"
    Assert-True (($global:fixtureSignCalls -join ',') -eq 'Stepwise.exe,uninst.e32.tmp,App06_Stepwise_Setup_v9.9.9.exe') 'Expected app-first, inner Setup.e32/uninst.e32.tmp, and outer installer signing calls.'
    $stagedInstaller = @(Get-ChildItem -LiteralPath "$fixture\build\release-staging" -Recurse -File -Filter 'App06_Stepwise_Setup_v9.9.9.exe' | Sort-Object LastWriteTimeUtc -Descending)
    Assert-True ($stagedInstaller.Count -ge 1) 'Expected staged installer artifact.'
    Assert-True ((Get-FileHash -LiteralPath "$release\App06_Stepwise_Setup_v9.9.9.exe").Hash -eq (Get-FileHash -LiteralPath $stagedInstaller[0].FullName).Hash) 'Promoted installer differs.'
    Assert-True (-not (Test-Path -LiteralPath "$release\Stepwise-Setup.v9.9.9.exe")) 'Unexpected installer alias created.'
    Assert-True (-not (Test-Path -LiteralPath "$release\Stepwise.v9.9.9.zip")) 'Unexpected portable ZIP created.'
    Assert-True ([IO.File]::ReadAllText("$build\dist\Stepwise\Stepwise.exe") -eq 'fixture unsigned app') 'Unsigned build modified.'
    Assert-True ([IO.File]::ReadAllText("$release\old-official.exe") -eq 'protected old release') 'Old official artifact modified.'
    Assert-True ([IO.File]::ReadAllText("$release\build-manifest.json") -eq 'protected old metadata') 'Old generic metadata modified.'
    # Full existing-version conflict guard must fail fast with zero signing calls and preserve release\
    $afterPromotion = @(Get-BundleInventory $release)
    $callsBeforeConflict = $global:fixtureSignCalls.Count
    $failed = $false
    try { & "$fixture\scripts\sign.ps1" -BuildRoot $build -SignToolPath "$fixture\signer.ps1" -CertificateThumbprint 'fixture-thumbprint' -InnoCompilerPath "$fixture\compiler.ps1" }
    catch { $failed = $_.Exception.Message -like '*Existing local release artifacts for 9.9.9 already exist*App06_Stepwise_Setup_v9.9.9.exe*' }
    Assert-True $failed 'Existing-version release conflict was not rejected upfront.'
    Assert-True ($global:fixtureSignCalls.Count -eq $callsBeforeConflict) 'Signing was invoked despite existing-version release conflict.'
    Assert-BundleInventory $release $afterPromotion
    $script:checks++
    $beforeRejectCalls = $global:fixtureSignCalls.Count
    $provenancePath = "$build\build-input.json"
    $provenanceText = [IO.File]::ReadAllText($provenancePath)
    $provenance = $provenanceText | ConvertFrom-Json
    foreach ($badCase in @('tests','commit')) {
        $provenance = $provenanceText | ConvertFrom-Json
        if ($badCase -eq 'tests') { $provenance.tests_passed = $false } else { $provenance.git_commit='wrong-commit' }
        Write-ReleaseJson $provenancePath $provenance
        $failed=$false
        try { & "$fixture\scripts\sign.ps1" -BuildRoot $build -SignToolPath "$fixture\signer.ps1" -CertificateThumbprint 'fixture-thumbprint' -InnoCompilerPath "$fixture\compiler.ps1" }
        catch { $failed = $_.Exception.Message -like '*provenance*' }
        Assert-True $failed "Invalid provenance accepted: $badCase"
        Assert-True ($global:fixtureSignCalls.Count -eq $beforeRejectCalls) 'Signing was invoked before provenance rejection.'
    }
    [IO.File]::WriteAllText($provenancePath,$provenanceText)
    [IO.File]::AppendAllText("$build\test-results.txt", 'tampered test evidence')
    $failed=$false
    try { & "$fixture\scripts\sign.ps1" -BuildRoot $build -SignToolPath "$fixture\signer.ps1" -CertificateThumbprint 'fixture-thumbprint' -InnoCompilerPath "$fixture\compiler.ps1" }
    catch { $failed = $_.Exception.Message -like '*test evidence*' }
    Assert-True $failed 'Modified test evidence accepted.'
    Assert-True ($global:fixtureSignCalls.Count -eq $beforeRejectCalls) 'Signing invoked for modified test evidence.'
    Write-Output "PASS: $script:checks real-orchestration fixture assertions; fake signer/compiler, no signing or publication."
} finally {
    Set-Location -LiteralPath $originalLocation.Path
    $absolute = [IO.Path]::GetFullPath($fixture)
    $temp = [IO.Path]::GetFullPath([IO.Path]::GetTempPath()).TrimEnd('\') + '\'
    if (-not $absolute.StartsWith($temp,[StringComparison]::OrdinalIgnoreCase) -or (Split-Path -Leaf $absolute) -notlike 'stepwise-orchestration-*') { throw 'Unsafe fixture cleanup target.' }
    Remove-Item -LiteralPath $absolute -Recurse -Force
    Remove-Variable fixtureSignCalls,fixtureFailInstaller,fixtureFailSigner,fixtureFailInnerSigner,fixtureCorruptInnerSig,fixtureSkipInnerSign -Scope Global -ErrorAction SilentlyContinue
}
