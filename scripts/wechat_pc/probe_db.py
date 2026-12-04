"""⚠ 已废弃：这是 PC 端方案，最终被手机端方案取代。
   保留仅作经验参考，不要运行。见 docs/PC-端尝试与失败.md。
"""

"""微信 4.x PC 端数据库探测。

关键点：
  微信正在运行时会独占锁定数据库文件，
  必须用 FileShare.ReadWrite 才能读（模仿备份工具的做法）。

探测目标：
  1. 文件是否加密（看文件头）
  2. 加密方式（SQLCipher 4 的特征）
  3. 页大小、salt
"""

import os
import struct
import sys

sys.stdout.reconfigure(encoding='utf-8')

ACC = r'<WECHAT_DATA_DIR>\wxid_EXAMPLE_MEMBER_C'
MSG_DIR = os.path.join(ACC, 'db_storage', 'message')


def read_head(path, n=64):
    """用共享模式读取文件头，绕过微信的独占锁。"""
    import ctypes
    from ctypes import wintypes

    GENERIC_READ = 0x80000000
    FILE_SHARE_READ = 0x00000001
    FILE_SHARE_WRITE = 0x00000002
    OPEN_EXISTING = 3
    FILE_ATTRIBUTE_NORMAL = 0x80

    CreateFileW = ctypes.windll.kernel32.CreateFileW
    CreateFileW.restype = wintypes.HANDLE
    CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                            wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD,
                            wintypes.HANDLE]

    h = CreateFileW(path, GENERIC_READ,
                    FILE_SHARE_READ | FILE_SHARE_WRITE,
                    None, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, None)

    if h == -1 or h == 0xFFFFFFFFFFFFFFFF:
        err = ctypes.get_last_error()
        return None, f'CreateFileW failed (err={err})'

    try:
        buf = ctypes.create_string_buffer(n)
        read = wintypes.DWORD(0)
        ok = ctypes.windll.kernel32.ReadFile(h, buf, n,
                                             ctypes.byref(read), None)
        if not ok:
            return None, 'ReadFile failed'
        return buf.raw[:read.value], None
    finally:
        ctypes.windll.kernel32.CloseHandle(h)


def analyze(name, path):
    print('=' * 66)
    print('=== %s ===' % name)
    size = os.path.getsize(path)
    print('  大小: %d bytes (%.1f MB)' % (size, size / 1024 / 1024))

    head, err = read_head(path, 64)
    if head is None:
        print('  ❌ 读取失败: %s' % err)
        return None

    print('  前 64 字节:')
    for i in range(0, min(64, len(head)), 16):
        chunk = head[i:i + 16]
        hexs = ' '.join('%02x' % b for b in chunk)
        ascii_ = ''.join(chr(b) if 32 <= b < 127 else '.' for b in chunk)
        print('    %04x  %-48s %s' % (i, hexs, ascii_))

    # 判断
    if head.startswith(b'SQLite format 3'):
        print('  → ✅ 明文 SQLite')
        return {'encrypted': False}
    else:
        print('  → 🔒 已加密（非明文 SQLite）')
        # SQLCipher 4 的 salt 是前 16 字节
        salt = head[:16]
        print('  salt (前16字节): %s' % salt.hex())
        return {'encrypted': True, 'salt': salt.hex(), 'size': size}


print('#' * 66)
print('# 微信 4.x PC 端数据库探测')
print('#' * 66)
print()
print('账号目录: %s' % ACC)
print('消息目录: %s' % MSG_DIR)
print()

if not os.path.isdir(MSG_DIR):
    print('❌ 目录不存在')
    sys.exit(1)

targets = []
for f in sorted(os.listdir(MSG_DIR)):
    if f.endswith('.db'):
        targets.append(f)

print('发现 %d 个 .db 文件: %r' % (len(targets), targets))
print()

results = {}
for f in targets:
    p = os.path.join(MSG_DIR, f)
    r = analyze(f, p)
    if r:
        results[f] = r
    print()

print('=' * 66)
print('=== 汇总 ===')
for f, r in results.items():
    if r['encrypted']:
        print('  %-24s 🔒 加密  salt=%s' % (f, r['salt'][:16]))
    else:
        print('  %-24s ✅ 明文' % f)
