param([string]$RepositoryRoot = (Split-Path -Parent $PSScriptRoot))
$ErrorActionPreference = 'Stop'
$repoPath = (Resolve-Path -LiteralPath $RepositoryRoot).Path
$toolRoot = Join-Path $repoPath '.tools'
New-Item -ItemType Directory -Path $toolRoot -Force | Out-Null
$spec = Get-Content -LiteralPath (Join-Path $repoPath 'config/report-toolchain.json') -Raw | ConvertFrom-Json
foreach ($name in @('libreoffice','graphviz','poppler')) {
    $item = $spec.$name
    $archivePath = Join-Path $toolRoot $item.archive
    if (-not (Test-Path -LiteralPath $archivePath)) {
        Invoke-WebRequest -Uri $item.url -OutFile $archivePath
    }
    if ((Get-FileHash -LiteralPath $archivePath -Algorithm SHA256).Hash.ToLowerInvariant() -ne $item.sha256) {
        throw "Tool archive hash mismatch: $archivePath"
    }
}
$office = Join-Path $toolRoot 'libreoffice'
if (-not (Test-Path -LiteralPath (Join-Path $office 'program/soffice.com'))) {
    # Administrative extraction only: no global install, associations or desktop UI.
    $process = Start-Process -FilePath 'msiexec.exe' -ArgumentList @('/a', ('"' + (Join-Path $toolRoot 'libreoffice.msi') + '"'), '/qn', ('TARGETDIR="' + $office + '"')) -Wait -PassThru -WindowStyle Hidden
    if ($process.ExitCode -ne 0) { throw "LibreOffice extraction failed: $($process.ExitCode)" }
}
$graphviz = Join-Path $toolRoot 'graphviz'
if (-not (Test-Path -LiteralPath (Join-Path $graphviz 'bin/dot.exe'))) {
    $sevenZip = (Get-Command '7z.exe' -ErrorAction SilentlyContinue).Source
    if (-not $sevenZip) { $sevenZip = 'C:\Program Files\7-Zip\7z.exe' }
    if (-not (Test-Path -LiteralPath $sevenZip)) { throw '7-Zip is needed to extract the pinned Graphviz package.' }
    & $sevenZip x (Join-Path $toolRoot 'graphviz.exe') "-o$graphviz" '-y' | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'Graphviz extraction failed' }
}
$poppler = Join-Path $toolRoot 'poppler'
if (-not (Test-Path -LiteralPath $poppler)) {
    Expand-Archive -LiteralPath (Join-Path $toolRoot 'poppler.zip') -DestinationPath $poppler
}
$rasterizers = @(Get-ChildItem -LiteralPath $poppler -Recurse -Filter 'pdftoppm.exe' -File)
if ($rasterizers.Count -ne 1) { throw 'Expected exactly one portable Poppler rasterizer' }
$tools = [ordered]@{
    dot = (Join-Path $graphviz 'bin/dot.exe')
    soffice = (Join-Path $office 'program/soffice.com')
    pdftoppm = $rasterizers[0].FullName
    font_file = (Join-Path $office 'Fonts/LiberationSans-Regular.ttf')
}
foreach ($path in $tools.Values) {
    if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { throw "Missing reporting tool or font: $path" }
}
$tools | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $toolRoot 'report-tools.json') -Encoding UTF8
Write-Output (Join-Path $toolRoot 'report-tools.json')
