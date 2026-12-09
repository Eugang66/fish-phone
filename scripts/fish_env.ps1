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

# ---- adb 路径 ----
# 不设的话脚本会自动找常见位置和 PATH，设了更稳
# （必须在序列号之前：探测序列号要用到 adb）
if (-not $env:FISH_PHONE_ADB) {
    $candidates = @(
        'C:\platform-tools\adb.exe',
        "$env:LOCALAPPDATA\Android\Sdk\platform-tools\adb.exe",
        "$env:USERPROFILE\platform-tools\adb.exe",
        "$env:USERPROFILE\.noir\tools\platform-tools\adb.exe"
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

# ---- 设备序列号 ----
#
# ★ 不要在这里写死序列号 ★
#
# 序列号属于「某台机器上的某一部手机」。把它烤进包里，
# 这个包对别人就是坏的（而且以后会静默操作到错误的设备）。
# 第八轮实测抓到过：C:\Users\<某人>\... 这类路径写死，
# 换台机器直接卡住，还让人以为是 adb 找不到。
#
# 现在的顺序：
#   1. 调用方已经设了 FISH_PHONE_SERIAL  → 直接用
#   2. adb 上只连着一台设备            → 自动用它
#   3. 连着多台                        → 留空，让脚本报出有哪些，让人来选
#
# 要固定某台机器：
#     $env:FISH_PHONE_SERIAL = 'xxxx'    （在调用前设好）
if (-not $env:FISH_PHONE_SERIAL) {
    $devs = @()
    if ($env:FISH_PHONE_ADB -and (Test-Path $env:FISH_PHONE_ADB)) {
        $out = & $env:FISH_PHONE_ADB devices 2>$null
        if ($out) {
            $devs = @($out | Select-Object -Skip 1 |
                ForEach-Object { ($_ -split '\s+')[0] } |
                Where-Object { $_ })
        }
    }
    if ($devs.Count -eq 1) {
        $env:FISH_PHONE_SERIAL = $devs[0]
    }
}

# ---- UTF-8 输出 ----
# Windows 控制台默认 GBK，中文和 emoji 会乱码或崩。
# 这一行解决所有 python 脚本的输出问题，不用每个脚本自己 reconfigure。
$env:PYTHONIOENCODING = 'utf-8'

# ---- 回显（确认设上了）----
Write-Host "FISH_PHONE_SERIAL = $env:FISH_PHONE_SERIAL"
Write-Host "FISH_PHONE_ADB    = $(if ($env:FISH_PHONE_ADB) { $env:FISH_PHONE_ADB } else { '(未找到，脚本会再试)' })"
