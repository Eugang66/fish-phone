"""⚠ 已废弃：这是 PC 端方案，最终被手机端方案取代。
   保留仅作经验参考，不要运行。见 docs/PC-端尝试与失败.md。
"""

"""拆解：微信 4.x PC 端密钥提取的可能性。

已知（实测）：
  5 个数据库全部加密
  每个库的 salt 都不同 → 确认「单主密钥 + 每库 salt」架构
  微信版本 4.2.1.11

社区结论（调研所得）：
  4.1.10+ 采用「零驻留」：enc_key 派生后即用即弃
  但：主密钥（master key）在 cfg 结构里，可读

本脚本逐层探测，看能走到哪一步：
  Layer 1: 进程内存是否可读
  Layer 2: 能否找到主密钥特征
  Layer 3: 能否派生并验证
"""

import ctypes
import os
import subprocess
import sys
from ctypes import wintypes

sys.stdout.reconfigure(encoding='utf-8')

print('#' * 66)
print('# 密钥提取逐层探测')
print('#' * 66)

# ===========================================================================
# Layer 1: 进程可读性
# ===========================================================================

print()
print('=== Layer 1: 进程内存可读性 ===')

# 找 Weixin.exe 主进程（有窗口的那个）
out = subprocess.run(
    ['powershell', '-Command',
     "Get-Process Weixin -ErrorAction SilentlyContinue | "
     "Where-Object {$_.MainWindowTitle} | "
     "Select-Object -First 1 -ExpandProperty Id"],
    capture_output=True, encoding='utf-8', errors='replace')

pid_str = (out.stdout or '').strip()
if pid_str:
    pid = int(pid_str)
    print('  找到主进程 PID: %d' % pid)
else:
    print('  ⚠ 没找到有窗口的进程，取第一个')
    out2 = subprocess.run(
        ['powershell', '-Command',
         "Get-Process Weixin -ErrorAction SilentlyContinue | "
         "Select-Object -First 1 -ExpandProperty Id"],
        capture_output=True, encoding='utf-8', errors='replace')
    pid_str = (out2.stdout or '').strip()
    pid = int(pid_str) if pid_str else None
    print('  使用 PID: %s' % pid)

if not pid:
    print('  ❌ 微信未运行')
    sys.exit(1)

# 尝试打开进程
PROCESS_QUERY_INFORMATION = 0x0400
PROCESS_VM_READ = 0x0010

OpenProcess = ctypes.windll.kernel32.OpenProcess
OpenProcess.restype = wintypes.HANDLE
OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]

h = OpenProcess(PROCESS_QUERY_INFORMATION | PROCESS_VM_READ, False, pid)

if h == -1 or h == 0:
    err = ctypes.get_last_error()
    print('  ❌ OpenProcess 失败 (err=%d)' % err)
    if err == 5:
        print('     权限不足 —— 需要管理员权限，或者微信有反调试保护')
    print()
    print('  结论：Layer 1 失败，无法读内存')
    sys.exit(0)

print('  ✅ OpenProcess 成功 (handle=%s)' % h)

# ===========================================================================
# Layer 2: 枚举内存区域
# ===========================================================================

print()
print('=== Layer 2: 内存区域枚举 ===')

# 用 VirtualQueryEx 遍历
class MEMORY_BASIC_INFORMATION(ctypes.Structure):
    _fields_ = [
        ('BaseAddress', ctypes.c_void_p),
        ('AllocationBase', ctypes.c_void_p),
        ('AllocationProtect', wintypes.DWORD),
        ('__alignment1', wintypes.DWORD),
        ('RegionSize', ctypes.c_size_t),
        ('State', wintypes.DWORD),
        ('Protect', wintypes.DWORD),
        ('Type', wintypes.DWORD),
        ('__alignment2', wintypes.DWORD),
    ]


VirtualQueryEx = ctypes.windll.kernel32.VirtualQueryEx
VirtualQueryEx.restype = ctypes.c_size_t
VirtualQueryEx.argtypes = [wintypes.HANDLE, ctypes.c_void_p,
                           ctypes.POINTER(MEMORY_BASIC_INFORMATION),
                           ctypes.c_size_t]

MEM_COMMIT = 0x1000
PAGE_READABLE = (0x02, 0x04, 0x20, 0x40)  # READONLY, READWRITE, EXECUTE_READ, EXECUTE_READWRITE

mbi = MEMORY_BASIC_INFORMATION()
addr = 0
regions = []
total_readable = 0

while VirtualQueryEx(h, ctypes.c_void_p(addr), ctypes.byref(mbi), ctypes.sizeof(mbi)):
    if mbi.State == MEM_COMMIT and mbi.Protect in PAGE_READABLE:
        regions.append((mbi.BaseAddress, mbi.RegionSize,
                        mbi.Protect, mbi.Type))
        total_readable += mbi.RegionSize
    addr = (mbi.BaseAddress or 0) + mbi.RegionSize
    if addr > 0x7FFFFFFFFFFF:
        break

print('  可读区域: %d 个' % len(regions))
print('  可读总量: %.1f MB' % (total_readable / 1024 / 1024))

# ===========================================================================
# Layer 3: 找主密钥特征
# ===========================================================================

print()
print('=== Layer 3: 搜索密钥特征 ===')
print()
print('  社区方法：找 WCDB Config.Cipher 结构，读 +0x2B8 偏移的主密钥')
print('  特征字符串（可能在内存中）:')
for s in ('com.Tencent.WCDB', 'Config.Cipher', 'WCDB'):
    print('    %r' % s)

print()
print('  ⚠ 完整扫描整个进程内存需要几分钟，且微信可能触发反调试')
print('  这一步先不执行，只报告可行性')

# 抽样：读前几个区域，看 ReadProcessMemory 能否工作
print()
print('=== 抽样验证：ReadProcessMemory 是否可用 ===')

ReadProcessMemory = ctypes.windll.kernel32.ReadProcessMemory
ReadProcessMemory.restype = wintypes.BOOL
ReadProcessMemory.argtypes = [wintypes.HANDLE, ctypes.c_void_p,
                              ctypes.c_void_p, ctypes.c_size_t,
                              ctypes.POINTER(ctypes.c_size_t)]

if regions:
    base, size, prot, typ = regions[0]
    read_size = min(size, 4096)
    buf = ctypes.create_string_buffer(read_size)
    bytes_read = ctypes.c_size_t(0)

    ok = ReadProcessMemory(h, ctypes.c_void_p(base), buf, read_size,
                           ctypes.byref(bytes_read))
    if ok:
        print('  ✅ ReadProcessMemory 成功')
        print('     读地址: 0x%x, 读 %d 字节' % (base, bytes_read.value))
        print('     内容预览: %r' % buf.raw[:32])
    else:
        err = ctypes.get_last_error()
        print('  ❌ ReadProcessMemory 失败 (err=%d)' % err)

ctypes.windll.kernel32.CloseHandle(h)
print()
print('  已关闭句柄')

# ===========================================================================
# 结论
# ===========================================================================

print()
print('=' * 66)
print('=== 可行? 性结论 ===')
print()
print('  Layer 1 (打开进程):    以实际结果为准')
print('  Layer 2 (枚举内存):    以实际结果为准')
print('  Layer 3 (提取密钥):    未执行，需完整扫描')
print()
print('  需要注意的风险：')
print('  1. 微信 4.1.10+ 主密钥在 cfg 结构，但结构偏移随版本变化')
print('  2. 微信有反调试（可能检测 ptrace/调试器）')
print('  3. 需要管理员权限')
print()
print('  备用路径（更稳妥）：')
print('  - 用社区工具 WeChatMsg / wcdb-key-tool')
print('  - 它们已经处理了版本适配')
