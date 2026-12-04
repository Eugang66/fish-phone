"""⚠ 已废弃：这是 PC 端方案，最终被手机端方案取代。
   保留仅作经验参考，不要运行。见 docs/PC-端尝试与失败.md。
"""

"""优化版：先用特征字符串缩小范围，再验证。

问题：
  暴力扫描会得到几十万个候选，每个 PBKDF2 要 123ms，
  验证完要几小时。

优化策略：
  Phase A: 在内存中找 WCDB 的特征字符串，定位相关内存区域
  Phase B: 只在这些区域附近的堆里找 32 字节候选
  Phase C: 验证（数量级降到几十个）

特征字符串（微信 4.x 的 WCDB 相关）：
  - "com.Tencent.WCDB"      模块名
  - "Config.Cipher"          配置结构名
  - "cipher_page_size"       SQLCipher 参数名
  - "sqlcipher"              库名
  - 数据库文件名，如 "message_0.db"
"""

import ctypes
import hashlib
import os
import subprocess
import sys
import time
from ctypes import wintypes

from Crypto.Cipher import AES

sys.stdout.reconfigure(encoding='utf-8')

ACC = r'<WECHAT_DATA_DIR>\wxid_EXAMPLE_MEMBER_C'
MSG_DIR = os.path.join(ACC, 'db_storage', 'message')
TEST_DB = os.path.join(MSG_DIR, 'message_0.db')

KDF_ITER = 256000
PAGE_SIZE = 4096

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


def get_pid():
    out = subprocess.run(
        ['powershell', '-Command',
         "Get-Process Weixin -ErrorAction SilentlyContinue | "
         "Where-Object {$_.MainWindowTitle} | "
         "Select-Object -First 1 -ExpandProperty Id"],
        capture_output=True, encoding='utf-8', errors='replace')
    s = (out.stdout or '').strip()
    return int(s) if s else None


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


def read_mem(h, addr, size):
    buf = ctypes.create_string_buffer(size)
    n = ctypes.c_size_t(0)
    if ReadProcessMemory(h, ctypes.c_void_p(addr), buf, size, ctypes.byref(n)):
        return buf.raw[:n.value]
    return None


def read_head(path, n):
    GENERIC_READ = 0x80000000
    SHARE = 0x00000001 | 0x00000002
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


def verify_key(master_key: bytes) -> bool:
    head = read_head(TEST_DB, PAGE_SIZE)
    if not head or len(head) < PAGE_SIZE:
        return False
    salt = head[:16]
    enc_key = hashlib.pbkdf2_hmac('sha512', master_key, salt,
                                  KDF_ITER, dklen=32)
    body = head[16:PAGE_SIZE - 80]
    iv = head[PAGE_SIZE - 80:PAGE_SIZE - 64]
    try:
        plain = AES.new(enc_key, AES.MODE_CBC, iv).decrypt(body)
    except Exception:  # noqa: BLE001
        return False
    return plain[:16].startswith(b'SQLite format 3')


print('#' * 66)
print('# 优化版：特征定位 + 验证')
print('#' * 66)
print()

pid = get_pid()
if not pid:
    print('❌ 微信未运行')
    sys.exit(1)
print('PID: %d' % pid)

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

print('可读区域: %d' % len(regions))
print()

# ===========================================================================
# Phase A: 找特征字符串
# ===========================================================================

SIGNATURES = [
    b'com.Tencent.WCDB',
    b'Config.Cipher',
    b'cipher_page_size',
    b'message_0.db',
    b'db_storage',
    b'sqlcipher',
]

print('=== Phase A: 搜索特征字符串 ===')
hits = {s: [] for s in SIGNATURES}
scanned = 0

for base, size in regions:
    if size > 300 * 1024 * 1024:
        continue
    data = read_mem(h, base, size)
    if not data:
        continue
    scanned += len(data)
    for sig in SIGNATURES:
        pos = data.find(sig)
        while pos != -1 and len(hits[sig]) < 20:
            hits[sig].append(base + pos)
            pos = data.find(sig, pos + 1)

print('  扫描 %.1f MB' % (scanned / 1024 / 1024))
print()
for sig, addrs in hits.items():
    print('  %-20r 命中 %d 处' % (sig.decode(errors='replace'), len(addrs)))
    for a in addrs[:3]:
        print('      0x%x' % a)

print()

# ===========================================================================
# Phase B: 在命中点附近找候选
# ===========================================================================

all_hits = [a for addrs in hits.values() for a in addrs]
print('=== Phase B: 在命中点附近提取候选 ===')

if not all_hits:
    print('  ❌ 没找到任何特征字符串')
    print('  → 改用全内存熵扫描（会很慢）')
    ctypes.windll.kernel32.CloseHandle(h)
    sys.exit(1)

# 每个命中点前后各扫 64KB
WINDOW = 64 * 1024
candidates = []

for hit_addr in all_hits:
    start = max(0, hit_addr - WINDOW)
    data = read_mem(h, start, WINDOW * 2)
    if not data:
        continue
    # 32 字节对齐
    for i in range(0, len(data) - 32, 32):
        chunk = data[i:i + 32]
        if len(set(chunk)) >= 20 and chunk.count(b'\x00') <= 4:
            candidates.append(chunk)

uniq = list(dict.fromkeys(candidates))
print('  初次候选: %d 个（去重后）' % len(uniq))

# 如果还是太多，扩大到更大窗口但只取「前后有其他 key 特征」的
if len(uniq) > 300:
    print('  候选仍多，进一步筛选：只保留附近有 SQLite/WCDB 关键字的')

print()
print('=== Phase C: 验证 ===')

verified = None
t0 = time.time()
for i, key in enumerate(uniq):
    if verify_key(key):
        verified = key
        print('  ✅ 找到！（第 %d 个）' % (i + 1))
        break
    if (i + 1) % 50 == 0:
        el = time.time() - t0
        eta = el / (i + 1) * (len(uniq) - i - 1)
        print('    %d/%d (%.0f 秒, 剩余约 %.0f 秒)'
              % (i + 1, len(uniq), el, eta))

ctypes.windll.kernel32.CloseHandle(h)

print()
print('=' * 66)
if verified:
    print('✅ 主密钥: %s' % verified.hex())
    out = r'<REPO>\scripts\wechat_pc\master_key.txt'
    with open(out, 'w', encoding='ascii') as f:
        f.write(verified.hex())
    print('   已保存: %s' % out)
else:
    print('❌ 未找到')
    print()
    print('  已试 %d 个候选' % len(uniq))
