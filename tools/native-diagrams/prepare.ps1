# Build the native diagram and session validation extensions in a fresh work copy.
param([Parameter(Mandatory)][string]$Installation, [string]$Name = 'diagram-runner')
$ErrorActionPreference = 'Stop'
$validator = & "$PSScriptRoot/../session-validation/prepare.ps1" -Installation $Installation -Name $Name
$app = Split-Path -Path $validator -Parent
$tool = $PSScriptRoot
$classes = Join-Path (Split-Path -Path $app -Parent) 'diagram-classes'
New-Item -ItemType Directory -Path $classes -Force | Out-Null
$lib=(Get-ChildItem "$app/plugins" -Filter '*.jar' | Where-Object {$_.Name -match '^(org\.eclipse\.(core\.(resources|runtime|jobs|commands)|equ(inox\.(common|app|registry|preferences))|osgi|gmf\.runtime\.notation|emf\.(common|ecore|edit|transaction|ecore.xmi)|sirius(\.common|\.model|\.ui|\.diagram|\.diagram\.model|\.diagram\.ui)?|ui|ui\.workbench|jface)|org\.polarsys\.capella\.core\.(commandline\.core(\.ui)?|validation\.commandline|sirius\.analysis))_'} | Select-Object -ExpandProperty FullName) -join ';'
& "$app/jre/bin/javac.exe" -encoding UTF-8 -proc:none --release 17 -classpath $lib -d $classes "$tool/Diagrams.java"
if ($LASTEXITCODE) {throw "Compile failed"}
& "$app/jre/bin/jar.exe" cfm "$app/plugins/seh.diagrams_1.0.0.jar" "$tool/MANIFEST.MF" -C $classes . -C $tool plugin.xml
if ($LASTEXITCODE) {throw "Jar failed"}
$cfg="$app/configuration/org.eclipse.equinox.simpleconfigurator/bundles.info"
if (!(Select-String -Path $cfg -Pattern '^seh.diagrams,' -Quiet)) { Add-Content -LiteralPath $cfg -Value 'seh.diagrams,1.0.0,plugins/seh.diagrams_1.0.0.jar,4,false' -Encoding ASCII }
Write-Output $validator
