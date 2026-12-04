"""⚠ 已废弃：这是 PC 端方案，最终被手机端方案取代。
   保留仅作经验参考，不要运行。见 docs/PC-端尝试与失败.md。
"""

"""实战：扫描微信进程内存，找数据库主密钥。

方法（社区验证过）：
  1. 在内存中找 WCDB 的 Config.Cipher 特征
  2. 主密钥通常是一个 32 字节的高熵数据
  3. 用「派生 + 验证」来确认：拿候选密钥对每个库做 PBKDF2-HMAC-SHA512，
     然后解密第一页看是不是 SQLite 头

为什么用「验证」而不是「定位偏移」：
  偏移随版本变化，但「能解密成功」是硬标准。
  这样即使版本变了，只要能找到候选密钥就能验证。

流程：
  Phase 1: 扫描内存，收集所有 32 字节高熵块作为候选
  Phase 2: 对每个候选，派生并验证
  Phase 3: 找到能解开第一个库的密钥
"""

import ctypes
import hashlib
import os
import re
import subprocess
import sys
import time
from ctypes import wintypes

from Crypto.Cipher import AES

sys.stdout.reconfigure(encoding='utf-8')

# ===========================================================================
# 配置
# ===========================================================================

ACC = r'<WECHAT_DATA_DIR>\wxid_EXAMPLE_MEMBER_C'
MSG_DIR = os.path.join(ACC, 'db_storage', 'message')

# 测试用的库（最小的那个，验证快）
TEST_DB = os.path.join(MSG_DIR, 'message_0.db')

# SQLCipher 4 参数（社区验证）
KDF_ITER = 256000
PAGE_SIZE = 4096
IV_SIZE = 16
HMAC_SIZE = 64
RESERVE = IV_SIZE + HMAC_SIZE

# ===========================================================================
# Windows API
# ===========================================================================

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


def get_weixin_pid():
    out = subprocess.run(
        ['powershell', '-Command',
         "Get-Process Weixin -ErrorAction SilentlyContinue | "
         "Where-Object {$_.MainWindowTitle} | "
         "Select-Object -First 1 -ExpandProperty Id"],
        capture_output=True, encoding='utf-8', errors='replace')
    s = (out.stdout or '').strip()
    return int(s) if s else None


def open_process(pid):
    h = kernel32.OpenProcess(
        PROCESS_QUERY_INFORMATION | PROCESS_VM_READ, False, pid)
    return None if h in (None, -1, 0) else h


def enum_regions(h):
    VirtualQueryEx = kernel32.VirtualQueryEx
    VirtualQueryEx.restype = ctypes.c_size_t
    VirtualQueryEx.argtypes = [wintypes.HANDLE, ctypes.c_void_p,
                               ctypes.POINTER(MEMORY_BASIC_INFORMATION),
                               ctypes.c_size_t]

    mbi = MEMORY_BASIC_INFORMATION()
    addr = 0
    out = []
    while VirtualQueryEx(h, ctypes.c_void_p(addr), ctypes.byref(mbi),
                         ctypes.sizeof(mbi)):
        if (mbi.State == MEM_COMMIT
                and mbi.Protect in PAGE_READABLE
                and not (mbi.Protect & PAGE_GUARD)):
            out.append((mbi.BaseAddress or 0, mbi.RegionSize))
        addr = (mbi.BaseAddress or 0) + mbi.RegionSize
        if addr > 0x7FFFFFFFFFFF:
            break
    return out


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


# ===========================================================================
# 密钥验证
# ===========================================================================

def read_head(path, n):
    """共享模式读文件头。"""
    GENERIC_READ = 0x80000000
    FILE_SHARE_READ = 0x00000001
    FILE_SHARE_WRITE = 0x00000002
    OPEN_EXISTING = 3
    FILE_ATTRIBUTE_NORMAL = 0x80

    CreateFileW = kernel32.CreateFileW
    CreateFileW.restype = wintypes.HANDLE
    CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                            wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD,
                            wintypes.HANDLE]
    h = CreateFileW(path, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE,
                    None, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, None)
    if h in (None, -1, 0) or h == 0xFFFFFFFFFFFFFFFF:
        return None
    try:
        buf = ctypes.create_string_buffer(n)
        read = wintypes.DWORD(0)
        if not kernel32.ReadFile(h, buf, n, ctypes.byref(read), None):
            return None
        return buf.raw[:read.value]
    finally:
        kernel32.CloseHandle(h)


def verify_key(master_key: bytes, db_path: str) -> bool:
    """用主密钥派生并验证能否解开这个库。"""
    head = read_head(db_path, PAGE_SIZE)
    if not head or len(head) < PAGE_SIZE:
        return False

    salt = head[:16]
    # 跳过 salt 之后的第一页
    page1 = head[16:PAGE_SIZE] if len(head) >= PAGE_SIZE else head[16:]

    # 社区参数：PBKDF2-HMAC-SHA512, 256000 轮
    enc_key = hashlib.pbkdf2_hmac('sha512', master_key, salt,
                                  KDF_ITER, dklen=32)

    # 解密第一页
    # 布局：[16:4016]=数据 | [4016:4032]=IV | [4032:4096]=HMAC
    if len(head) < PAGE_SIZE:
        return False

    body = head[16:PAGE_SIZE - RESERVE]
    iv = head[PAGE_SIZE - HMAC_SIZE - IV_SIZE:PAGE_SIZE - HMAC_SIZE]

    try:
        cipher = AES.new(enc_key, AES.MODE_CBC, iv)
        plain = cipher.decrypt(body)
    except Exception:  # noqa: BLE001
        return False

    # 第一页解密后应该有 SQLite 头
    return plain[:16].startswith(b'SQLite format 3')


# ===========================================================================
# Phase 1: 扫描候选密钥
# ===========================================================================

print('#' * 66)
print('# 微信 4.x 主密钥提取')
print('#' * 66)
print()

pid = get_weixin_pid()
if not pid:
    print('❌ 微信未运行')
    sys.exit(1)
print('PID: %d' % pid)

h = open_process(pid)
if not h:
    print('❌ 无法打开进程（需要管理员权限？）')
    sys.exit(1)
print('✅ 进程已打开')
print()

regions = enum_regions(h)
print('可读区域: %d 个' % len(regions))

# 计算总大小
total = sum(s for _, s in regions)
print('可读总量: %.1f MB' % (total / 1024 / 1024))
print()

print('=== Phase 1: 扫描高熵 32 字节块 ===')
print('  规则：')
print('    - 32 字节对齐')
print('    - 熵高的块（避免全零、重复模式）')
print()

# 熵检测：统计不同字节值的数量
def is_high_entropy(b: bytes) -> bool:
    if len(set(b)) < 20:      # 不同字节太少 → 低熵
        return False
    if b.count(b'\x00') > 4:   # 太多零
        return False
    return True


candidates = []
scanned = 0
t0 = time.time()

for base, size in regions:
    # 跳过超大区域（可能是映射文件）
    if size > 200 * 1024 * 1024:
        continue

    data = read_mem(h, base, size)
    if not data:
        continue
    scanned += len(data)

    # 32 字节对齐扫描
    for i in range(0, len(data) - 32, 32):
        chunk = data[i:i + 32]
        if is_high_entropy(chunk):
            candidates.append(chunk)

    if len(candidates) > 200000:
        print('  候选过多，提前停止')
        break

elapsed = time.time() - t0
print('  扫描: %.1f MB, 耗时 %.0f 秒' % (scanned / 1024 / 1024, elapsed))
print('  候选密钥: %d 个' % len(candidates))
print()

# 去重
uniq = list(dict.fromkeys(candidates))
print('  去重后: %d 个' % len(uniq))
print()

if not uniq:
    print('❌ 没有找到候选')
    ctypes.windll.kernel32.CloseHandle(h)
    sys.exit(1)

# ===========================================================================
# Phase 2: 验证
# ===========================================================================

print('=== Phase 2: 验证候选密钥 ===')
print('  用 PBKDF2-HMAC-SHA512 (256000 轮) 派生 + AES 解密验证')
print('  目标库: message_0.db')
print()

# 先测速度
t0 = time.time()
test_key = uniq[0]
verify_key(test_key, TEST_DB)
per_ms = (time.time() - t0) * 1000
print('  单个验证耗时: %.0f ms' % per_ms)
print('  预计总耗时: %.0f 秒（%d 个）'
      % (per_ms * len(uniq) / 1000, len(uniq)))
print()

if per_ms * len(uniq) > 600000:  # 超过 10 分钟
    print('  ⚠ 太多候选，只测前 2000 个')
    uniq = uniq[:2000]

found = None
t0 = time.time()
for i, key in enumerate(uniq):
    if verify_key(key, TEST_DB):
        found = key
        print('  ✅ 找到密钥（第 %d 个）!' % (i + 1))
        break
    if (i + 1) % 200 == 0:
        el = time.time() - t0
        print('    已测 %d/%d (%.0f 秒)' % (i + 1, len(uniq), el))

ctypes.windll.kernel32.CloseHandle(h)

print()
print('=' * 66)
if found:
    print('✅ 成功！主密钥:')
    print('  hex: %s' % found.hex())
    print()
    # 保存
    out = r'<REPO>\scripts\wechat_pc\master_key.txt'
    with open(out, 'w', encoding='ascii') as f:
        f.write(found.hex())
    print('  已保存到: %s' % out)
else:
    print('❌ 没找到')
    print()
    print('  可能原因：')
    print('  1. 主密钥不在 32 字节对齐位置')
    print('  2. 熵检测条件太严/太松')
    print('  3. 需要从 cfg 结构的 +0x2B8 偏移精确读取')
    print('  4. 微信版本 4.2.1.11 的加密参数与假设不同')
    print()
    print('  下一步：改用社区工具 wcdb-key-tool 或 WeChatMsg')
