# 鱼的手机 · 环境变量
#
# 用法（注意前面那个点 + 空格，叫 dot-source）：
#     . .\scripts\fish_env.ps1
#     python scripts/listen.py read 会话名
#
# 为什么需要这个文件：
#     FISH_PHONE_SERIAL / FISH_PHONE_ADB 只对当前进程有效。
#     DSH 每次工具调用都是新的 pwsh 进程，所以每条命令前都要重设一遍。
#     写入用户级环境变量在沙箱里会失败：
#         [Environment]::SetEnvironmentVariable(...,'User')
#         → SecurityException: 不允许所请求的注册表访问权
#
#     所以每个仓库自带一份，dot-source 一下就行。
#
# 改这里：# 下面两行按你的机器改

# ---- 设备序列号 ----
# 拿法：adb devices 第一列
if (-not $env:FISH_PHONE_SERIAL) {
    $env:FISH_PHONE_SERIAL = '设备序列号'
}

# ---- adb 路径 ----
# 不设的话脚本会自动找常见位置和 PATH，设了更稳
if (-not $env:FISH_PHONE_ADB) {
    $candidates = @(
        'C:\platform-tools\adb.exe',
        "$env:LOCALAPPDATA\Android\Sdk\platform-tools\adb.exe",
        'C:\Users\用户X\.noir\tools\platform-tools\adb.exe'
    )
    foreach ($c in $candidates) {
        if (Test-Path $c) {
            $env:FISH_PHONE_ADB = $c
            break
        }
    }
    if (-not $env:FISH_PHONE_ADB) {
        $cmd = Get-Command adb -ErrorAction SilentlyContinue
        if ($cmd) { $env:FISH_PHONE_ADB = $cmd.Source }
    }
}

# ---- UTF-8 输出 ----
# Windows 控制台默认 GBK，中文和 emoji 会乱码或崩。
# 这一行解决所有 python 脚本的输出问题，不用每个脚本自己 reconfigure。
$env:PYTHONIOENCODING = 'utf-8'

# ---- 回显（确认设上了）----
Write-Host "FISH_PHONE_SERIAL = $env:FISH_PHONE_SERIAL"
Write-Host "FISH_PHONE_ADB    = $(if ($env:FISH_PHONE_ADB) { $env:FISH_PHONE_ADB } else { '(未找到，脚本会再试)' })"
