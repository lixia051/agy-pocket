#Requires -Version 7.2
param(
    [string]$Keystore,
    [string]$KeyAlias = 'agy-pocket',
    [string]$Out
)

$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
if (!$env:ANDROID_HOME -or !$env:JAVA_HOME) {
    throw 'Set ANDROID_HOME to the Android SDK and JAVA_HOME to your JDK.'
}

$Tools = Join-Path $env:ANDROID_HOME 'build-tools\36.0.0'
$Platform = Join-Path $env:ANDROID_HOME 'platforms\android-35\android.jar'
$Build = Join-Path $PSScriptRoot 'build'
$Stage = Join-Path $Build ([Guid]::NewGuid().ToString('N'))
$Gen = Join-Path $Stage 'gen'
$Classes = Join-Path $Stage 'classes'
$Dex = Join-Path $Stage 'dex'
New-Item -ItemType Directory -Force $Gen,$Classes,$Dex | Out-Null

try {
    $Aapt = Join-Path $Tools 'aapt2.exe'
    $Compiled = Join-Path $Stage 'resources.zip'
    $Raw = Join-Path $Stage 'raw.apk'
    $Aligned = Join-Path $Stage 'aligned.apk'
    & $Aapt compile --dir (Join-Path $PSScriptRoot 'res') -o $Compiled
    & $Aapt link -o $Raw -I $Platform --manifest (Join-Path $PSScriptRoot 'AndroidManifest.xml') --java $Gen $Compiled

    $Sources = @(
        (Get-ChildItem -LiteralPath (Join-Path $PSScriptRoot 'src') -Recurse -Filter '*.java').FullName
        (Get-ChildItem -LiteralPath $Gen -Recurse -Filter '*.java').FullName
    )
    & (Join-Path $env:JAVA_HOME 'bin\javac.exe') -encoding UTF-8 -source 8 -target 8 -Xlint:-options -classpath $Platform -d $Classes @Sources
    $Bytecode = (Get-ChildItem -LiteralPath $Classes -Recurse -Filter '*.class').FullName
    & (Join-Path $Tools 'd8.bat') --lib $Platform --min-api 26 --output $Dex @Bytecode
    & python -c 'import sys, zipfile; z=zipfile.ZipFile(sys.argv[1], "a"); z.write(sys.argv[2], "classes.dex"); z.close()' $Raw (Join-Path $Dex 'classes.dex')
    & (Join-Path $Tools 'zipalign.exe') -f 4 $Raw $Aligned

    if (!$Out) {
        $Out = Join-Path $Build $(if ($Keystore) { 'AGY-Pocket.apk' } else { 'AGY-Pocket-unsigned.apk' })
    }
    if ($Keystore) {
        $keyPath = (Resolve-Path -LiteralPath $Keystore).Path
        $Signer = Join-Path $Tools 'apksigner.bat'
        $SignArgs = @('sign','--v4-signing-enabled','false','--ks',$keyPath,'--ks-key-alias',$KeyAlias,'--out',$Out)
        if ($env:AGY_POCKET_SIGN_PASSWORD) { $SignArgs += @('--ks-pass','env:AGY_POCKET_SIGN_PASSWORD') }
        & $Signer @SignArgs $Aligned
        & $Signer verify --verbose $Out
    } else {
        Copy-Item -LiteralPath $Aligned -Destination $Out -Force
    }
    Write-Output (Resolve-Path -LiteralPath $Out).Path
} finally {
    $stageAbsolute = [IO.Path]::GetFullPath($Stage)
    $buildAbsolute = [IO.Path]::GetFullPath($Build).TrimEnd('\') + '\'
    if ($stageAbsolute.StartsWith($buildAbsolute, [StringComparison]::OrdinalIgnoreCase) -and (Test-Path -LiteralPath $stageAbsolute)) {
        Remove-Item -LiteralPath $stageAbsolute -Recurse -Force
    }
}
