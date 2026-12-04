"""⚠ 已废弃：这是 PC 端方案，最终被手机端方案取代。
   保留仅作经验参考，不要运行。见 docs/PC-端尝试与失败.md。
"""

"""改进版：用 WCDB 结构特征精确定位主密钥。

问题复盘：
  上一版在特征字符串附近 64KB 窗口里取了 15199 个 32 字节候选，
  每个都要 123ms 的 PBKDF2 验证 → 总共要 30 分钟，且已跑 7850 个没命中。

  说明「32 字节对齐 + 高熵」这个筛选条件太宽，
  真实密钥混在里面但排序靠后。

改进思路（三层精确化）：

  1. 用「指针链」而不是「字符串附近」
     WCDB 的 Cipher 配置是一个结构体，主密钥是结构体里的一个字段。
     社区方法：找 cfg 指针 → 读 cfg+0x2B8

  2. 优先验证「内存布局合理」的候选
     真密钥旁边通常有其他配置字段（page_size=4096、kdf_iter=256000）
     用这些值做上下文判断

  3. 用 HMAC 快速预筛（不需要 PBKDF2）
     SQLCipher 4 的 HMAC 校验比 PBKDF2 快得多，
     虽然 HMAC key 也需要派生，但可以用「先验证结构」减少 PBKDF2 次数

最重要的一点：
  既然社区已有成熟工具，应该先用现成的。
  wcdb-key-tool / WeChatMsg 已经处理了版本适配。
"""

import ctypes
import hashlib
import os
import struct
import subprocess
import sys
import time
from ctypes import wintypes

from Crypto.Cipher import AES

sys.stdout.reconfigure(encoding='utf-8')

ACC = r'<WECHAT_DATA_DIR>\wxid_EXAMPLE_MEMBER_C'
MSG_DIR = os.path.join(ACC, 'db_storage', 'message')
DB_NAMES = ['message_0.db', 'biz_message_0.db', 'message_resource.db']

kernel32 = ctypes.windll.kernel32
PROCESS_QUERY_INFORMATION = 0x0400
PROCESS_VM_READ = 0x0010
MEM_COMMIT = 0x1000
PAGE_READABLE = (0x02, 0x04, 0x20, 0x40)
PAGE_GUARD = 0x100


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


VirtualQueryEx = kernel32.VirtualQueryEx
VirtualQueryEx.restype = ctypes.c_size_t
VirtualQueryEx.argtypes = [wintypes.HANDLE, ctypes.c_void_p,
                           ctypes.POINTER(MEMORY_BASIC_INFORMATION),
                           ctypes.c_size_t]
ReadProcessMemory = kernel32.ReadProcessMemory
ReadProcessMemory.restype = wintypes.BOOL
ReadProcessMemory.argtypes = [wintypes.HANDLE, ctypes.c_void_p,
                              ctypes.c_void_p, ctypes.c_size_t,
                              ctypes.POINTER(ctypes.c_size_t)]


def get_pid():
    out = subprocess.run(
        ['powershell', '-Command',
         "Get-Process Weixin -ErrorAction SilentlyContinue | "
         "Where-Object {$_.MainWindowTitle} | "
         "Select-Object -First 1 -ExpandProperty Id"],
        capture_output=True, encoding='utf-8', errors='replace')
    s = (out.stdout or '').strip()
    return int(s) if s else None


def read_mem(h, addr, size):
    buf = ctypes.create_string_buffer(size)
    n = ctypes.c_size_t(0)
    if ReadProcessMemory(h, ctypes.c_void_p(addr), buf, size, ctypes.byref(n)):
        return buf.raw[:n.value]
    return None


def read_head(path, n):
    GENERIC_READ = 0x80000000
    SHARE = 3
    OPEN_EXISTING = 3
    FA = 0x80
    CreateFileW = kernel32.CreateFileW
    CreateFileW.restype = wintypes.HANDLE
    CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                            wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD,
                            wintypes.HANDLE]
    hh = CreateFileW(path, GENERIC_READ, SHARE, None, OPEN_EXISTING, FA, None)
    if hh in (None, -1, 0) or hh == 0xFFFFFFFFFFFFFFFF:
        return None
    try:
        buf = ctypes.create_string_buffer(n)
        r = wintypes.DWORD(0)
        if not kernel32.ReadFile(hh, buf, n, ctypes.byref(r), None):
            return None
        return buf.raw[:r.value]
    finally:
        kernel32.CloseHandle(hh)


# 预先读所有库的 salt 和第一页（避免验证时反复读盘）
print('=== 预读数据库 ===')
db_info = {}
for name in DB_NAMES:
    p = os.path.join(MSG_DIR, name)
    if not os.path.exists(p):
        continue
    head = read_head(p, 4096)
    if head and len(head) >= 4096:
        db_info[name] = {
            'salt': head[:16],
            'body': head[16:4096 - 80],
            'iv': head[4096 - 80:4096 - 64],
        }
        print('  %-24s salt=%s' % (name, head[:16].hex()[:16]))
print()


def verify_with_any(master_key: bytes, max_tries=1) -> str | None:
    """用主密钥验证，返回能解开的库名。

    优化：先在最小的库上试，成功就返回。
    """
    for name, info in db_info.items():
        enc_key = hashlib.pbkdf2_hmac('sha512', master_key, info['salt'],
                                      256000, dklen=32)
        try:
            plain = AES.new(enc_key, AES.MODE_CBC, info['iv']).decrypt(info['body'])
        except Exception:  # noqa: BLE001
            continue
        if plain[:16].startswith(b'SQLite format 3'):
            return name
    return None


print('#' * 66)
print('# 精确提取：用内存布局特征')
print('#' * 66)
print()

pid = get_pid()
if not pid:
    print('❌ 微信未运行')
    sys.exit(1)

h = kernel32.OpenProcess(PROCESS_QUERY_INFORMATION | PROCESS_VM_READ,
                         False, pid)
if not h or h == -1:
    print('❌ 无法打开进程')
    sys.exit(1)

# 枚举区域
mbi = MEMORY_BASIC_INFORMATION()
addr = 0
regions = []
while VirtualQueryEx(h, ctypes.c_void_p(addr), ctypes.byref(mbi),
                     ctypes.sizeof(mbi)):
    if (mbi.State == MEM_COMMIT and mbi.Protect in PAGE_READABLE
            and not (mbi.Protect & PAGE_GUARD)):
        regions.append((mbi.BaseAddress or 0, mbi.RegionSize))
    addr = (mbi.BaseAddress or 0) + mbi.RegionSize
    if addr > 0x7FFFFFFFFFFF:
        break

print('=== 策略：找「配置结构」而不是「字节流」 ===')
print()
print('  思路：')
print('    WCDB 的 Cipher 配置里有这些常量：')
print('      kdf_iter      = 256000 (0x3E800)')
print('      page_size     = 4096   (0x1000)')
print('    主密钥通常就在这些常量附近的内存里。')
print()
print('  做法：')
print('    1. 在内存中找 256000 这个整数（多字节序都试）')
print('    2. 在它前后 4KB 范围内取 32 字节候选')
print('    3. 验证')
print()

# 找 256000 = 0x0003E800
print('=== 扫描 kdf_iter 常量 ===')
patterns = [
    struct.pack('<I', 256000),
    struct.pack('<Q', 256000),
]

hits = []
scanned = 0
t0 = time.time()

for base, size in regions:
    if size > 300 * 1024 * 1024:
        continue
    data = read_mem(h, base, size)
    if not data:
        continue
    scanned += len(data)

    for pat in patterns:
        pos = data.find(pat)
        while pos != -1:
            hits.append(base + pos)
            pos = data.find(pat, pos + 1)
            if len(hits) > 5000:
                break
        if len(hits) > 5000:
            break
    if len(hits) > 5000:
        break

print('  扫描 %.1f MB, 耗时 %.0f 秒' % (scanned / 1024 / 1024, time.time() - t0))
print('  256000 命中: %d 处' % len(hits))
print()

if not hits:
    print('  ❌ 没找到 kdf_iter 常量')
    ctypes.windll.kernel32.CloseHandle(h)
    sys.exit(1)

# 在命中点附近取候选
print('=== 在 kdf_iter 附近取候选 ===')
WINDOW = 4096      # 前后各 4KB
candidates = []

for hit_addr in hits[:200]:   # 最多取 200 个命中点
    start = max(0, hit_addr - WINDOW)
    data = read_mem(h, start, WINDOW * 2)
    if not data:
        continue
    for i in range(0, len(data) - 32, 8):   # 8 字节对齐（比 32 更宽）
        chunk = data[i:i + 32]
        if len(set(chunk)) >= 20 and chunk.count(b'\x00') <= 4:
            candidates.append(chunk)

uniq = list(dict.fromkeys(candidates))
print('  候选: %d 个（去重后）' % len(uniq))
print()

print('=== 验证 ===')
found = None
found_in = None
t0 = time.time()

for i, key in enumerate(uniq):
    db = verify_with_any(key)
    if db:
        found = key
        found_in = db
        print('  ✅ 命中！（第 %d 个，解开 %s）' % (i + 1, db))
        break
    if (i + 1) % 100 == 0:
        el = time.time() - t0
        print('    %d/%d (%.0f 秒)' % (i + 1, len(uniq), el))

ctypes.windll.kernel32.CloseHandle(h)

print()
print('=' * 66)
if found:
    print('✅ 主密钥: %s' % found.hex())
    out = r'<REPO>\scripts\wechat_pc\master_key.txt'
    with open(out, 'w', encoding='ascii') as f:
        f.write(found.hex())
    print('   已保存: %s' % out)
    print()
    print('   验证：能解开 %s' % found_in)
    # 验证其他库
    print('   检查其他库...')
    for name in DB_NAMES:
        if name == found_in or name not in db_info:
            continue
        if verify_with_any(found) == name:
            print('     ✓ %s' % name)
        else:
            print('     ✗ %s' % name)
else:
    print('❌ 未找到')
    print('   已试 %d 个候选' % len(uniq))
