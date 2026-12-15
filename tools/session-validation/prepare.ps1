# Build in a new isolated copy. Leave the user's installation and workspace untouched.
param([Parameter(Mandatory)][string]$Installation, [string]$Name = 'session-validator')
$ErrorActionPreference = 'Stop'
if ($Name -notmatch '^[A-Za-z0-9][A-Za-z0-9_-]*$') { throw 'Use a simple work directory name' }
$root = (Resolve-Path (Join-Path $PSScriptRoot '../..')).Path
$tempRoot = Join-Path $root "work/$Name"
if (Test-Path -LiteralPath $tempRoot) { throw "Destination already exists: $tempRoot" }
$distribution = (Resolve-Path -LiteralPath $Installation).Path
if (-not (Test-Path -LiteralPath "$distribution/jre/bin/javac.exe")) { throw 'Capella with the bundled JDK is required' }
if (-not (Test-Path "$distribution/plugins/org.polarsys.capella.core.validation.commandline_7.1.0.*.jar")) { throw 'Requires Capella 7.1.0' }
$app = Join-Path $tempRoot 'capella'
New-Item -ItemType Directory -Path $app | Out-Null
foreach ($item in @('plugins','configuration','features','jre','p2','dropins','capella.ini','capella.exe','capellac.exe','.eclipseproduct','artifacts.xml','epl-v10.html','notice.html')) {
    Copy-Item -LiteralPath (Join-Path $distribution $item) -Destination $app -Recurse
}
$tool = $PSScriptRoot
$classes="$tempRoot/classes"; New-Item -ItemType Directory -Path $classes | Out-Null
& "$app/jre/bin/javac.exe" -proc:none --release 17 -classpath "$app/plugins/*" -d $classes "$tool/SessionValidation.java"
if ($LASTEXITCODE) {throw "compile failed"}
& "$app/jre/bin/jar.exe" cfm "$app/plugins/seh.validation.session_1.0.0.jar" "$tool/MANIFEST.MF" -C $classes . -C $tool plugin.xml
if ($LASTEXITCODE) {throw "jar failed"}
$cfg="$app/configuration/org.eclipse.equinox.simpleconfigurator/bundles.info"
if (!(Select-String -Path $cfg -Pattern '^seh.validation.session,' -Quiet)) { Add-Content -LiteralPath $cfg -Value 'seh.validation.session,1.0.0,plugins/seh.validation.session_1.0.0.jar,4,false' -Encoding ASCII }
Write-Output "$app/capellac.exe"
