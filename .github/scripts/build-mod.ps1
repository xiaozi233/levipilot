param([string]$LlvmRoot = $env:LEVIPILOT_LLVM_ROOT)

$ErrorActionPreference = 'Stop'
if (-not $LlvmRoot) { throw 'Specify -LlvmRoot or LEVIPILOT_LLVM_ROOT (LLVM 22 required)' }
$compiler = Join-Path (Resolve-Path -LiteralPath $LlvmRoot).Path 'bin/clang-cl.exe'
if (-not (Test-Path -LiteralPath $compiler -PathType Leaf)) { throw "Compiler missing: $compiler" }
$compilerVersion = & $compiler --version
if ($LASTEXITCODE -ne 0 -or $compilerVersion[0] -notmatch 'clang version 22\.') {
    throw "LLVM 22 required: $compilerVersion"
}
$compilerVersion | Write-Output
$env:LEVIPILOT_LLVM_ROOT = (Resolve-Path -LiteralPath $LlvmRoot).Path
$env:PATH = (Join-Path $env:LEVIPILOT_LLVM_ROOT 'bin') + ';' + $env:PATH
$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot '../..')).Path
$logDirectory = Join-Path $repoRoot 'out'
New-Item -ItemType Directory -Path $logDirectory -Force | Out-Null
$buildLog = Join-Path $logDirectory 'ci-mod-build.log'

Push-Location (Join-Path $repoRoot 'mod/probe')
try {
    # Explicit tools avoid the older clang bundled with Visual Studio. Neither
    # xmake's installation nor the SDK needs a machine-specific path patch.
    $configureArgs = @(
        'f', '-y', '-p', 'windows', '-a', 'x64', '-m', 'release', '--target_type=client'
        "--cc=$compiler", "--cxx=$compiler"
    )
    # Configure clones xmake-repo and levimc-repo. Hosted runners occasionally
    # reset those transfers, which is not a project failure: retry, but drop any
    # clone that did not survive as a usable checkout, because a half-written
    # repository keeps failing the same way on every later attempt.
    $transient = 'RPC failed|Connection was reset|Recv failure|early EOF|' +
        'unexpected disconnect|fetch-pack|Could not resolve host|Failed to connect|' +
        'timed out|gnutls_handshake|SSL_ERROR|remote end hung up|returned error: 5'
    $attempts = 3
    $configureFailed = $true
    for ($attempt = 1; $attempt -le $attempts; $attempt++) {
        # Native stderr (xmake progress, the prelink helper) is not a terminating
        # error; only $LASTEXITCODE decides whether the build failed.
        $previousPreference = $ErrorActionPreference
        $ErrorActionPreference = 'Continue'
        try {
            $tee = @{ FilePath = $buildLog }
            if ($attempt -gt 1) { $tee['Append'] = $true }
            $configureOutput = & xmake @configureArgs 2>&1 | Tee-Object @tee
            $configureFailed = $LASTEXITCODE -ne 0
        } finally {
            $ErrorActionPreference = $previousPreference
        }
        if (-not $configureFailed) { break }
        $failureText = $configureOutput -join "`n"
        if ($attempt -ge $attempts -or $failureText -notmatch $transient) { break }
        Write-Output "===== configure attempt $attempt hit a transient download failure; retrying ====="
        if ($env:XMAKE_GLOBALDIR) {
            $repositories = Join-Path $env:XMAKE_GLOBALDIR '.xmake/repositories'
            foreach ($repo in Get-ChildItem -LiteralPath $repositories -Directory -ErrorAction SilentlyContinue) {
                # Only git clones can be half-written; generated repository
                # caches (build-artifacts) are left alone.
                if (-not (Test-Path -LiteralPath (Join-Path $repo.FullName '.git'))) { continue }
                & git -C $repo.FullName rev-parse --verify HEAD 2>$null | Out-Null
                if ($LASTEXITCODE -ne 0) {
                    Write-Output "Discarding incomplete repository clone: $($repo.Name)"
                    Remove-Item -LiteralPath $repo.FullName -Recurse -Force -ErrorAction SilentlyContinue
                }
            }
        }
        Start-Sleep -Seconds (15 * $attempt)
    }
    if ($configureFailed) {
        # Package install failures keep the compiler output in install.txt.
        # Surface it before failing so a clean runner failure is diagnosable.
        if ($env:XMAKE_GLOBALDIR) {
            $installLog = Get-ChildItem -Path (Join-Path $env:XMAKE_GLOBALDIR '.xmake/cache/packages') `
                -Recurse -Filter 'install.txt' -ErrorAction SilentlyContinue |
                Sort-Object LastWriteTime -Descending | Select-Object -First 1
            if ($installLog) {
                Write-Output "===== package install log: $($installLog.FullName) ====="
                Get-Content -LiteralPath $installLog.FullName | Write-Output
                Copy-Item -LiteralPath $installLog.FullName `
                    -Destination (Join-Path $logDirectory 'ci-install.log') -Force
            }
        }
        throw "xmake configure failed; see $buildLog"
    }
    $previousPreference = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        & xmake -j4 -y 2>&1 | Tee-Object -FilePath $buildLog -Append
        $buildFailed = $LASTEXITCODE -ne 0
    } finally {
        $ErrorActionPreference = $previousPreference
    }
    if ($buildFailed) { throw "xmake build failed; see $buildLog" }
    foreach ($name in @('probe.dll', 'probe.pdb', 'manifest.json')) {
        $artifact = Join-Path 'bin/probe' $name
        if (-not (Test-Path -LiteralPath $artifact -PathType Leaf)) { throw "Missing output: $artifact" }
    }
    Get-FileHash -LiteralPath 'bin/probe/probe.dll' -Algorithm SHA256
} finally {
    Pop-Location
}
