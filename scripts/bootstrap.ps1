# Native zero-Python / zero-Node Windows PowerShell bootstrap shared by start.bat and scripts\install_tts.bat.
param(
    [ValidateSet("serve", "cli")]
    [string]$Mode = "serve",
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$CliArgs
)

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$RootDir = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot "..")).Path
Set-Location -LiteralPath $RootDir

$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"
$Port = if ($env:GGYY_PORT) { [int]$env:GGYY_PORT } else { 8765 }
$env:GGYY_PORT = "$Port"
$DataDir = if ($env:GGYY_DATA_DIR) { $env:GGYY_DATA_DIR } else { Join-Path $RootDir "data" }
$BinDir = if ($env:GGYY_BIN_DIR) { $env:GGYY_BIN_DIR } else { Join-Path $RootDir "bin" }
$Mirror = if ($env:GGYY_MIRROR) { $env:GGYY_MIRROR } else { "auto" }
$ProxyUrl = if ($env:GGYY_INSTALL_PROXY) { $env:GGYY_INSTALL_PROXY } else { "" }

$LockFile = Join-Path $RootDir "backend\backend.lock"
$ExpectedLockSha = "8f4c559e6905aa2931dda4af021d45bf2d90e2e3435cd938486d8b0be586f543"

$UvWhlCn = "https://pypi.tuna.tsinghua.edu.cn/packages/26/a1/b803c73a9ad6e224bb63f13d3bc8a41372e9f071732fd5084505a9eac425/uv-0.13.17-py3-none-win_amd64.whl"
$UvWhlGlobal = "https://files.pythonhosted.org/packages/26/a1/b803c73a9ad6e224bb63f13d3bc8a41372e9f071732fd5084505a9eac425/uv-0.13.17-py3-none-win_amd64.whl"
$UvWhlSha = "fca08cd01f184648b77bd260809d6d536ec3ebf4d38e143618000630366b1b16"

$UvZipGlobal = "https://github.com/astral-sh/uv/releases/download/0.13.17/uv-x86_64-pc-windows-msvc.zip"
$UvZipSha = "36f0b1614657755db8782842a627bc56f293a6275cfc5d14fa2d62b215646a55"

$PyMirrorCn = "https://registry.npmmirror.com/-/binary/python-build-standalone"
$PypiCn1 = "https://pypi.tuna.tsinghua.edu.cn/simple"
$PypiCn2 = "https://mirrors.aliyun.com/pypi/simple"
$PypiGlobal = "https://pypi.org/simple"

function Test-Writable {
    try {
        New-Item -ItemType Directory -Force -Path (Join-Path $DataDir "tmp") | Out-Null
        New-Item -ItemType Directory -Force -Path $BinDir | Out-Null
        $probe = Join-Path $DataDir ("tmp\.write_test_" + [guid]::NewGuid().ToString("N"))
        [System.IO.File]::WriteAllBytes($probe, @())
        Remove-Item -LiteralPath $probe -Force
    } catch {
        Write-Error "错误：当前目录不可写（$DataDir）。请将压缩包解压到桌面或普通用户文件夹后双击启动。"
        exit 1
    }
}

function Ensure-Uv {
    $bundled = Join-Path $BinDir "uv.exe"
    if (Test-Path -LiteralPath $bundled) { return $bundled }
    $cmd = Get-Command uv -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }

    Add-Type -AssemblyName System.IO.Compression.FileSystem
    while ($true) {
        Write-Host "首次启动：正在下载并校验独立包管理工具 uv 0.13.17…"
        $candidates = @()
        if ($Mirror -eq "cn") {
            $candidates += @{ Kind = "whl"; Url = $UvWhlCn; Sha = $UvWhlSha; Member = "uv-0.13.17.data/scripts/uv.exe" }
        } elseif ($Mirror -eq "global") {
            $candidates += @{ Kind = "whl"; Url = $UvWhlGlobal; Sha = $UvWhlSha; Member = "uv-0.13.17.data/scripts/uv.exe" }
            $candidates += @{ Kind = "zip"; Url = $UvZipGlobal; Sha = $UvZipSha; Member = "uv.exe" }
        } else {
            $candidates += @{ Kind = "whl"; Url = $UvWhlCn; Sha = $UvWhlSha; Member = "uv-0.13.17.data/scripts/uv.exe" }
            $candidates += @{ Kind = "whl"; Url = $UvWhlGlobal; Sha = $UvWhlSha; Member = "uv-0.13.17.data/scripts/uv.exe" }
            $candidates += @{ Kind = "zip"; Url = $UvZipGlobal; Sha = $UvZipSha; Member = "uv.exe" }
        }

        foreach ($c in $candidates) {
            $tmpPkg = Join-Path $DataDir ("tmp\uv_" + [guid]::NewGuid().ToString("N") + ".zip")
            $tmpExe = Join-Path $DataDir ("tmp\uv_" + [guid]::NewGuid().ToString("N") + ".exe")
            try {
                $iwrParams = @{ Uri = $c.Url; OutFile = $tmpPkg; UseBasicParsing = $true; TimeoutSec = 180 }
                if ($ProxyUrl) { $iwrParams["Proxy"] = $ProxyUrl }
                Invoke-WebRequest @iwrParams
                $actual = (Get-FileHash -LiteralPath $tmpPkg -Algorithm SHA256).Hash.ToLowerInvariant()
                if ($actual -ne $c.Sha) {
                    Write-Warning "下载文件 SHA-256 校验不符，已丢弃并切换下一来源。"
                    continue
                }
                $zip = [System.IO.Compression.ZipFile]::OpenRead($tmpPkg)
                try {
                    $entry = $zip.Entries | Where-Object { $_.FullName.Replace("\", "/") -eq $c.Member } | Select-Object -First 1
                    if (-not $entry) { continue }
                    [System.IO.Compression.ZipFileExtensions]::ExtractToFile($entry, $tmpExe, $true)
                } finally {
                    $zip.Dispose()
                }
                Move-Item -LiteralPath $tmpExe -Destination $bundled -Force
                return $bundled
            } catch {
                continue
            } finally {
                if (Test-Path -LiteralPath $tmpPkg) { Remove-Item -LiteralPath $tmpPkg -Force -ErrorAction SilentlyContinue }
                if (Test-Path -LiteralPath $tmpExe) { Remove-Item -LiteralPath $tmpExe -Force -ErrorAction SilentlyContinue }
            }
        }

        Write-Host "联网获取 uv 失败。请选择：[1] 国内镜像重试  [2] 官方源重试  [3] 输入 HTTP 代理重试  [q] 退出"
        $ans = Read-Host "请输入选项"
        switch ($ans) {
            "1" { $script:Mirror = "cn" }
            "2" { $script:Mirror = "global" }
            "3" { $script:ProxyUrl = Read-Host "请输入代理地址 (如 http://127.0.0.1:7890)" }
            default { exit 1 }
        }
    }
}

function Invoke-UvClean {
    param([string]$UvExe, [string[]]$Arguments, [hashtable]$ExtraEnv = @{})
    $saved = @{}
    $clearKeys = @("UV_INDEX", "UV_DEFAULT_INDEX", "UV_PYTHON_INSTALL_MIRROR", "PIP_INDEX_URL", "PIP_EXTRA_INDEX_URL", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY")
    foreach ($k in $clearKeys) {
        $saved[$k] = [Environment]::GetEnvironmentVariable($k, "Process")
        [Environment]::SetEnvironmentVariable($k, $null, "Process")
    }
    if ($ProxyUrl) {
        [Environment]::SetEnvironmentVariable("HTTP_PROXY", $ProxyUrl, "Process")
        [Environment]::SetEnvironmentVariable("HTTPS_PROXY", $ProxyUrl, "Process")
    }
    foreach ($kv in $ExtraEnv.GetEnumerator()) {
        [Environment]::SetEnvironmentVariable($kv.Key, $kv.Value, "Process")
    }
    try {
        & $UvExe @Arguments
        return ($LASTEXITCODE -eq 0)
    } finally {
        foreach ($k in $clearKeys) {
            [Environment]::SetEnvironmentVariable($k, $saved[$k], "Process")
        }
    }
}

function Prepare-BackendPython {
    Test-Writable
    $env:PATH = "$BinDir;$env:PATH"

    if ($env:GGYY_PYTHON) {
        if (-not (Test-Path -LiteralPath $env:GGYY_PYTHON)) {
            Write-Error "错误：指定的解释器不存在（GGYY_PYTHON=$($env:GGYY_PYTHON)）。"
            exit 1
        }
        return $env:GGYY_PYTHON
    }

    if (-not (Test-Path -LiteralPath $LockFile)) {
        Write-Error "错误：缺少后端锁文件 $LockFile。"
        exit 1
    }
    $lockSha = (Get-FileHash -LiteralPath $LockFile -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($lockSha -ne $ExpectedLockSha) {
        Write-Error "错误：后端锁文件摘要不符（$LockFile），请重新解压完整交付包。"
        exit 1
    }

    $venvDir = if ($env:GGYY_VENV_DIR) { $env:GGYY_VENV_DIR } else { Join-Path $RootDir ".venv" }
    $venvPy = Join-Path $venvDir "Scripts\python.exe"
    $stamp = Join-Path $venvDir ".studio-backend.stamp"

    if ((Test-Path -LiteralPath $venvPy) -and (Test-Path -LiteralPath $stamp)) {
        $currentStamp = (Get-Content -LiteralPath $stamp -Raw).Trim()
        if ($currentStamp -eq $lockSha) {
            return $venvPy
        }
    }

    $uvExe = Ensure-Uv
    while ($true) {
        Write-Host "正在准备独立 Python 3.12 与后端运行环境（仅首次需要）…"
        $pyOk = $false
        if (Test-Path -LiteralPath $venvPy) {
            $pyOk = $true
        } elseif (Invoke-UvClean $uvExe @("--no-config", "--no-python-downloads", "venv", "--python", "3.12", "--no-project", $venvDir)) {
            $pyOk = $true
        } else {
            $pyModes = @()
            if ($Mirror -ne "global") { $pyModes += "cn" }
            if ($Mirror -ne "cn") { $pyModes += "global" }
            foreach ($m in $pyModes) {
                $extra = if ($m -eq "cn") { @{ "UV_PYTHON_INSTALL_MIRROR" = $PyMirrorCn } } else { @{} }
                if ((Invoke-UvClean $uvExe @("--no-config", "python", "install", "3.12") $extra) -and
                    (Invoke-UvClean $uvExe @("--no-config", "--no-python-downloads", "venv", "--python", "3.12", "--no-project", $venvDir))) {
                    $pyOk = $true
                    break
                }
            }
        }

        $depsOk = $false
        if ($pyOk) {
            $indexes = switch ($Mirror) {
                "cn" { @($PypiCn1, $PypiCn2) }
                "global" { @($PypiGlobal) }
                default { @($PypiCn1, $PypiCn2, $PypiGlobal) }
            }
            if (Invoke-UvClean $uvExe @("--no-config", "--no-python-downloads", "pip", "install", "--offline", "--no-deps", "--require-hashes", "--link-mode", "copy", "--python", $venvPy, "-r", $LockFile)) {
                $depsOk = $true
            } else {
                foreach ($idx in $indexes) {
                    if (Invoke-UvClean $uvExe @("--no-config", "--no-python-downloads", "pip", "install", "--no-deps", "--require-hashes", "--link-mode", "copy", "--python", $venvPy, "--default-index", $idx, "-r", $LockFile)) {
                        $depsOk = $true
                        break
                    }
                }
            }
        }

        if ($pyOk -and $depsOk) {
            [System.IO.File]::WriteAllText($stamp, $lockSha)
            return $venvPy
        }

        Write-Host "后端环境安装失败。请选择：[1] 国内镜像重试  [2] 官方源重试  [3] 输入 HTTP 代理重试  [q] 退出"
        $ans = Read-Host "请输入选项"
        switch ($ans) {
            "1" { $script:Mirror = "cn" }
            "2" { $script:Mirror = "global" }
            "3" { $script:ProxyUrl = Read-Host "请输入代理地址 (如 http://127.0.0.1:7890)" }
            default { exit 1 }
        }
    }
}

function Test-StudioHealth {
    param([int]$CheckPort)
    try {
        $resp = Invoke-RestMethod -Uri "http://127.0.0.1:$CheckPort/api/system/health" -TimeoutSec 2 -NoProxy
        if ($resp.service -eq "ggyy-studio" -and $resp.ready -eq $true) { return "studio" }
    } catch {}
    $client = New-Object System.Net.Sockets.TcpClient
    try {
        $iar = $client.BeginConnect("127.0.0.1", $CheckPort, $null, $null)
        if ($iar.AsyncWaitHandle.WaitOne(400, $false) -and $client.Connected) { return "occupied" }
    } catch {} finally {
        $client.Close()
    }
    return "free"
}

if ($Mode -eq "cli") {
    $py = Prepare-BackendPython
    & $py -m backend.app.install_tts @CliArgs
    exit $LASTEXITCODE
}

foreach ($entry in @("index.html", "render-stage.html", "slot.html", "live2dcubismcore.min.js")) {
    $f = Join-Path $RootDir ("frontend\dist\" + $entry)
    if (-not (Test-Path -LiteralPath $f)) {
        Write-Error "错误：缺少前端静态入口文件 frontend\dist\$entry，请确认已完整解压发行包。"
        exit 1
    }
}

$portState = Test-StudioHealth -CheckPort $Port
if ($portState -eq "studio") {
    Write-Host "GGYY Studio 已在运行：http://127.0.0.1:$Port"
    if ($env:GGYY_NO_BROWSER -ne "1") { Start-Process "http://127.0.0.1:$Port" }
    exit 0
} elseif ($portState -eq "occupied") {
    Write-Error "错误：端口 $Port 已被其他程序占用（未终止既有程序）。请设置环境变量 GGYY_PORT=8766 后重新启动。"
    exit 1
}

$py = Prepare-BackendPython
Write-Host "正在启动 GGYY Live2D Studio 服务 (http://127.0.0.1:$Port)…"
$proc = Start-Process -FilePath $py -ArgumentList @("-m", "uvicorn", "backend.app.main:app", "--host", "127.0.0.1", "--port", "$Port") -NoNewWindow -PassThru
try {
    $ready = $false
    for ($i = 0; $i -lt 60; $i++) {
        if ($proc.HasExited) { break }
        if ((Test-StudioHealth -CheckPort $Port) -eq "studio") {
            $ready = $true
            break
        }
        Start-Sleep -Milliseconds 300
    }
    if (-not $ready) {
        Write-Error "错误：后端服务未能通过健康检查，请检查端口与控制台输出。"
        if (-not $proc.HasExited) { Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue }
        exit 1
    }
    Write-Host "GGYY Studio 已就绪：http://127.0.0.1:$Port （关闭本窗口即可停止服务）"
    if ($env:GGYY_NO_BROWSER -ne "1") { Start-Process "http://127.0.0.1:$Port" }
    $proc.WaitForExit()
    exit $proc.ExitCode
} finally {
    if (-not $proc.HasExited) {
        & taskkill /T /F /PID $proc.Id 2>$null | Out-Null
    }
}
