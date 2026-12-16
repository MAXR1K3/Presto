# 安装 / 卸载前关闭正在运行的 Presto（原名「鼠标场景切换」）：先请求正常退出（会恢复轮询率等设置），6 秒后仍在运行则强制结束
param([string]$Dir)
$ErrorActionPreference = 'SilentlyContinue'
if (-not $Dir.EndsWith('\')) { $Dir = $Dir + '\' }

# 1. 通过程序的单实例管道发送 quit
try {
    $pipe = New-Object System.IO.Pipes.NamedPipeClientStream('.', 'MouseSceneSwitcher', [System.IO.Pipes.PipeDirection]::Out)
    $pipe.Connect(1500)
    $bytes = [System.Text.Encoding]::ASCII.GetBytes('quit')
    $pipe.Write($bytes, 0, $bytes.Length)
    $pipe.Flush()
    $pipe.Dispose()
} catch {}

# 只认安装目录里的 pythonw / python（用 WMI 读路径，32 位安装程序也能读到 64 位进程的路径）
function Get-Ours {
    Get-CimInstance Win32_Process -Filter "Name='pythonw.exe' OR Name='python.exe'" |
        Where-Object { $_.ExecutablePath -and $_.ExecutablePath.StartsWith($Dir, [System.StringComparison]::OrdinalIgnoreCase) }
}

# 2. 等它自己退出（最多 6 秒）
for ($i = 0; $i -lt 30; $i++) {
    if (-not (Get-Ours)) { exit 0 }
    Start-Sleep -Milliseconds 200
}

# 3. 强制结束
Get-Ours | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
Start-Sleep -Milliseconds 500
exit 0
