$ErrorActionPreference='Stop'
$root=Split-Path $PSScriptRoot -Parent
$net=Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319'
$refs=@('PresentationFramework','PresentationCore','WindowsBase') | ForEach-Object {"/reference:$net\WPF\$_.dll"}
& "$net\csc.exe" /nologo /codepage:65001 /target:winexe /platform:x64 /optimize+ /reference:System.IO.Compression.dll /reference:System.Web.Extensions.dll /reference:System.Windows.Forms.dll /reference:System.Xaml.dll @refs "/win32icon:$PSScriptRoot\StereoStudio.ico" "/resource:$PSScriptRoot\Window.xaml,Window.xaml" "/resource:$PSScriptRoot\settings.json,settings.json" "/out:$root\Stereo Studio.exe" "$PSScriptRoot\Studio.cs" "$PSScriptRoot\Progress.cs" "$PSScriptRoot\Reinhard.cs" "$PSScriptRoot\Install.cs"
if ($LASTEXITCODE) { throw 'Stereo Studio build failed.' }
