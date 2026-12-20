<#
.SYNOPSIS
  Builds the server as a Windows app package (MSIX), installer\output\<Name>_<Version>.msix. Runs on the
  developer's PC or on GitHub, never on users' PCs.

  The package holds the same Python as the .exe installer (run installer\build.ps1 first: it assembles
  installer\build\python) and the server's code. Nothing else: at its first start the server sets itself
  up (raccontami_sync\firststart.py), downloading its packages, ffmpeg and the models into the data folder
  the reader chooses.

  Signing: the store a package is submitted to signs it, so a build for submission is unsigned. To install
  a build on a PC, sign it with a certificate whose subject is -Publisher and that the PC trusts (in
  Local Machine, Trusted People). The certificate and its password never go into this repository.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File installer\build-package.ps1
  (unsigned, local identity; version from version.json + ".0")
.EXAMPLE
  powershell -ExecutionPolicy Bypass -File installer\build-package.ps1 -Name X -Publisher "CN=Y" -Cert C:\certs\test.pfx -CertPasswordFile C:\certs\test.txt -Version 0.4.0.1
  (signed for a test install; a fourth version part other than 0 is for local update tests only)
#>
param(
    [string]$Version,                                     # four numbers; default: version.json + ".0"
    [string]$Name = 'Raccontami.Server.Local',            # the identity the store gives replaces these
    [string]$Publisher = 'CN=Raccontami Local Build',
    [string]$PublisherDisplayName = 'Brage Studio',
    # "Luccica server" with a u-grave, written by its code: Windows PowerShell reads this file as ANSI
    [string]$DisplayName = "L$([char]0xF9)ccica server",
    [int]$Port = 8765,                                    # the firewall rule: the server's default port
    [string]$Cert,                                        # a .pfx to sign with; none: unsigned
    [string]$CertPasswordFile
)
$ErrorActionPreference = 'Stop'
$Here = $PSScriptRoot
$Repo = Split-Path -Parent $Here
$Python = Join-Path $Here 'build\python'
$Out = Join-Path $Here 'output'
if (-not (Test-Path (Join-Path $Python 'pythonw.exe'))) { throw "No assembled Python in ${Python}: run installer\build.ps1 first" }

# the Windows SDK's tools (makeappx, makepri, signtool), newest version installed
$Kit = Get-ChildItem 'C:\Program Files (x86)\Windows Kits\10\bin\10.*\x64\makeappx.exe' -ErrorAction SilentlyContinue |
    Sort-Object { [version]$_.Directory.Parent.Name } | Select-Object -Last 1 | ForEach-Object { $_.DirectoryName }
if (-not $Kit) { throw 'The Windows SDK (makeappx.exe) is not installed' }

if (-not $Version) { $Version = (Get-Content (Join-Path $Repo 'version.json') -Raw | ConvertFrom-Json).version + '.0' }
if ($Version -notmatch '^\d+\.\d+\.\d+\.\d+$') { throw "Version must be four numbers: $Version" }
$Stage = Join-Path $Out "package-$Version"
$Msix = Join-Path $Out "$($Name)_$Version.msix"
if (Test-Path $Stage) { Remove-Item -Recurse -Force $Stage }
New-Item -ItemType Directory -Force $Stage | Out-Null

function Copy-Tree($From, $To) {
    robocopy $From $To /E /NFL /NDL /NJH /NJS /NP /XD __pycache__ /XF *.pyc | Out-Null
    if ($LASTEXITCODE -ge 8) { throw "robocopy $From failed ($LASTEXITCODE)" }
}

# Python, plus a .pth that puts app\ (the server's code) on its path
Copy-Tree $Python (Join-Path $Stage 'python')
Set-Content (Join-Path $Stage 'python\Lib\site-packages\raccontami-app.pth') '../../../app' -NoNewline

# the same files the .exe installer copies as the server's code (raccontami.iss, [Files])
foreach ($dir in 'raccontami_sync', 'install', 'tools', 'voices') { Copy-Tree (Join-Path $Repo $dir) (Join-Path $Stage "app\$dir") }
Copy-Item (Join-Path $Repo 'requirements*.txt'), (Join-Path $Repo 'version.json'), (Join-Path $Repo 'LICENSE'), (Join-Path $Repo 'README.md') (Join-Path $Stage 'app')

# read and written as UTF-8 by name: Windows PowerShell's Get-Content and Set-Content would use the ANSI code page,
# and the manifest says utf-8 (the display name has an accent)
$utf8 = New-Object System.Text.UTF8Encoding $false
$manifest = [IO.File]::ReadAllText((Join-Path $Here 'package\AppxManifest.xml'), $utf8).
    Replace('@NAME@', $Name).Replace('@PUBLISHER@', [Security.SecurityElement]::Escape($Publisher)).Replace('@VERSION@', $Version).
    Replace('@DISPLAYNAME@', [Security.SecurityElement]::Escape($DisplayName)).
    Replace('@PUBLISHERDISPLAYNAME@', [Security.SecurityElement]::Escape($PublisherDisplayName)).Replace('@PORT@', "$Port")
if ($manifest -match '@[A-Z]+@') { throw "Manifest placeholder left: $($Matches[0])" }
[IO.File]::WriteAllText((Join-Path $Stage 'AppxManifest.xml'), $manifest, $utf8)
& (Join-Path $Python 'python.exe') -I (Join-Path $Here 'package\make_assets.py') (Join-Path $Stage 'Assets')
if ($LASTEXITCODE) { throw 'Drawing the logos failed' }

# resources.pri: the index through which Windows finds the logo's sizes (targetsize-N, unplated for the taskbar)
$priConfig = Join-Path $Out "priconfig-$Version.xml"
& (Join-Path $Kit 'makepri.exe') createconfig /cf $priConfig /dq en-US /o | Out-Null
if ($LASTEXITCODE) { throw "makepri createconfig failed ($LASTEXITCODE)" }
& (Join-Path $Kit 'makepri.exe') new /pr $Stage /cf $priConfig /mn (Join-Path $Stage 'AppxManifest.xml') /of (Join-Path $Stage 'resources.pri') /o | Out-Null
if ($LASTEXITCODE) { throw "makepri new failed ($LASTEXITCODE)" }
Remove-Item $priConfig

if (Test-Path $Msix) { Remove-Item $Msix }
& (Join-Path $Kit 'makeappx.exe') pack /d $Stage /p $Msix /o | Select-Object -Last 2
if ($LASTEXITCODE) { throw "makeappx failed ($LASTEXITCODE)" }

if ($Cert) {
    $pw = Get-Content $CertPasswordFile -Raw
    & (Join-Path $Kit 'signtool.exe') sign /q /fd SHA256 /f $Cert /p $pw $Msix
    $code = $LASTEXITCODE
    Remove-Variable pw
    if ($code) { throw "signtool failed ($code)" }
}
Get-Item $Msix | ForEach-Object { "{0}  {1:N1} MB  {2}" -f $_.FullName, ($_.Length / 1MB), $(if ($Cert) { 'signed' } else { 'unsigned' }) }
