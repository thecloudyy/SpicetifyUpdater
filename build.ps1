param([switch]$Test)
$ErrorActionPreference = 'Stop'
Push-Location $PSScriptRoot
try {
    $compiler = Join-Path $env:WINDIR 'Microsoft.NET\Framework\v4.0.30319\csc.exe'
    if (!(Test-Path $compiler)) { throw 'Install .NET Framework 4.8 on Windows to build.' }
    New-Item -ItemType Directory -Force -Path build,dist | Out-Null

    # Keep the original 16, 32 and 64 px artwork. Copy ICO entries without re-encoding.
    $source = [IO.File]::ReadAllBytes("$PSScriptRoot\assets\icon.ico")
    $entries = @(0..([BitConverter]::ToUInt16($source, 4) - 1) |
        ForEach-Object { 6 + 16 * $_ } | Where-Object { $source[$_] -in 16,32,64 })
    $icon = [IO.BinaryWriter]::new([IO.File]::Create("$PSScriptRoot\build\icon.ico"))
    try {
        $icon.Write($source, 0, 4)
        $icon.Write([uint16]$entries.Count)
        $offset = 6 + 16 * $entries.Count
        foreach ($entry in $entries) {
            $icon.Write($source, $entry, 12)
            $icon.Write([int]$offset)
            $offset += [BitConverter]::ToInt32($source, $entry + 8)
        }
        foreach ($entry in $entries) {
            $icon.Write($source, [BitConverter]::ToInt32($source, $entry + 12), [BitConverter]::ToInt32($source, $entry + 8))
        }
    } finally { $icon.Dispose() }

    $flags = @('/nologo', '/optimize+', '/platform:anycpu', '/warnaserror+', '/codepage:65001',
        '/win32icon:build\icon.ico', '/win32manifest:src\app.manifest',
        '/r:System.IO.Compression.FileSystem.dll', '/r:System.IO.Compression.dll', '/r:System.Web.Extensions.dll')
    & $compiler @flags /target:winexe /out:dist\SpicetifyUpdater.exe src\*.cs
    if ($LASTEXITCODE) { throw 'Build failed.' }
    $size = (Get-Item dist\SpicetifyUpdater.exe).Length
    Write-Host "dist\SpicetifyUpdater.exe ($size bytes)"
    if ($Test) {
        if ($size -gt 100KB) { throw 'Exceeded 100 KiB size budget.' }
        & $compiler @flags /target:exe /main:SpicetifyUpdater.Tests /out:build\Tests.exe src\*.cs tests\Tests.cs
        if ($LASTEXITCODE) { throw 'Test compilation failed.' }
        & .\build\Tests.exe
        if ($LASTEXITCODE) { throw 'Tests failed.' }
    }
} finally { Pop-Location }
