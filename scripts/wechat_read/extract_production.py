from pathlib import Path
"""生产版：用已验证稳定的方式提取，时间戳走备用路径。

现状总结：
  ✅ 消息文本：33 条（col 无关，按内容模式匹配）
  ✅ 发送者 wxid：从内容前缀得到
  ⚠ 时间戳：hook 拿不到（列索引错乱）
  ⚠ 昵称：需要额外一步

时间戳备用方案：
  微信的消息时间可以从「会话列表的预览时间」推断
  或者：用 UI 树读聊天页的时间分隔符（br1）
  或者：用消息在列表中的相对顺序 + 已知锚点

这里用最稳的：
  1. 消息文本 + 发送者（已有）
  2. 时间戳标记为 unknown
  3. 顺序保留（hook 顺序 = SQLite 返回顺序 = 时间正序）

昵称映射：
  单独 hook contact 表查询
"""

import json
import os
import re
import subprocess
import sys
import time

sys.path.insert(0, str(__import__('pathlib').Path(__file__).resolve().parent.parent))
import _bootstrap  # noqa: F401  加了 scripts/ 和仓库根到 sys.path
sys.stdout.reconfigure(encoding='utf-8')

import frida

import send_v12 as V
from send_v12 import classify as v_classify, dump as v_dump, su as v_su

def _find_adb():
    """三级查找 adb：环境变量 → 常见位置 → PATH。"""
    import os
    import shutil

    env = os.environ.get('FISH_PHONE_ADB')
    if env and os.path.isfile(env):
        return env

    candidates = [
        os.path.expanduser('~/AppData/Local/Android/Sdk/platform-tools/adb.exe'),
        r'C:\platform-tools\adb.exe',
        '/usr/bin/adb',
        '/usr/local/bin/adb',
    ]
    for c in candidates:
        if os.path.isfile(c):
            return c

    found = shutil.which('adb')
    if found:
        return found

    return 'adb'          # 交给 PATH，报错时是清晰的「找不到 adb」


ADB = _find_adb()
SERIAL = os.environ.get('FISH_PHONE_SERIAL', '<你的设备序列号>')

def _require_serial():
    """启动时校验设备序列号，缺了立刻给指引。

    为什么要在启动时检查：
        如果不检查，SERIAL 会是一个占位符字符串，
        报错变成 "device <你的设备序列号> not online"。
        新手会以为手机没连上，去查 USB —— 实际是没配环境变量。
        在这里拦住，错误信息直接指向该做的事。
    """
    if not SERIAL or '<' in SERIAL or '你的' in SERIAL:
        raise SystemExit(
            '\n未配置设备序列号。\n'
            '\n  1. 插上手机，运行：adb devices\n'
            '  2. 拿到第一列（形如 你的序列号）\n'
            '  3. 设置环境变量：\n'
            '       PowerShell:  $env:FISH_PHONE_SERIAL = "那个值"\n'
            '       bash:        export FISH_PHONE_SERIAL=那个值\n'
            '\n  也可以先跑 python scripts/check_env.py 看缺什么。\n'
        )


_require_serial()

# 设环境变量：$env:FISH_PHONE_SERIAL = 'adb devices 里那个'
# 或用参数传入。这里是默认值，别人拿到代码要先改这个。
PKG = 'com.tencent.mm'
TARGET = sys.argv[1] if len(sys.argv) > 1 else '目标会话'

JS = r'''
function log(m) { send({ kind: 'log', msg: m }); }

var mods = Process.enumerateModules();
var wcdb = mods.filter(function(m) {
    return m.name.toLowerCase().indexOf('wcdb') !== -1;
});
if (wcdb.length === 0) { send({ kind: 'ready', ok: false }); }
else {
    var m = wcdb[0];
    var byName = {};
    m.enumerateExports().forEach(function(e) { byName[e.name] = e.address; });
    log('模块 ' + m.name);

    var colBytes = byName['sqlite3_column_bytes']
        ? new NativeFunction(byName['sqlite3_column_bytes'], 'int', ['pointer','int'])
        : null;

    var flat = [];
    var MAX = 80000;

    function push(col, type, value) {
        if (flat.length >= MAX) return;
        flat.push({ c: col, t: type, v: value });
    }

    if (byName['sqlite3_column_text']) {
        Interceptor.attach(byName['sqlite3_column_text'], {
            onEnter: function(a) { this.s = a[0]; this.c = a[1].toInt32(); },
            onLeave: function(rv) {
                if (rv.isNull()) return;
                var n = 0;
                if (colBytes) { try { n = colBytes(this.s, this.c); } catch(e) {} }
                if (n <= 0 || n > 16384) return;
                try {
                    push(this.c, 's',
                         Array.from(new Uint8Array(rv.readByteArray(n))));
                } catch(e) {}
            }
        });
        log('HOOK text');
    }

    if (byName['sqlite3_column_int']) {
        Interceptor.attach(byName['sqlite3_column_int'], {
            onEnter: function(a) { this.s = a[0]; this.c = a[1].toInt32(); },
            onLeave: function(rv) { push(this.c, 'i', rv.toInt32()); }
        });
        log('HOOK int');
    }

    if (byName['sqlite3_column_int64']) {
        Interceptor.attach(byName['sqlite3_column_int64'], {
            onEnter: function(a) { this.s = a[0]; this.c = a[1].toInt32(); },
            onLeave: function(rv) {
                try { push(this.c, 'i64', rv.toInt64().toString()); } catch(e) {}
            }
        });
        log('HOOK int64');
    }

    setInterval(function() {
        if (flat.length) { send({ kind: 'flat', flat: flat }); flat = []; }
    }, 1500);

    send({ kind: 'ready', ok: true });
}
'''


def main():
    print('目标会话: %r' % TARGET)
    dev = frida.get_usb_device(timeout=10)
    v_su('input keyevent KEYCODE_WAKEUP')
    time.sleep(1)

    procs = dev.enumerate_processes()
    mm = [p for p in procs if p.name == 'com.tencent.mm']
    if not mm:
        v_su('am force-stop com.tencent.mm')
        time.sleep(2)
        pid = dev.spawn([PKG])
        session = dev.attach(pid)
        dev.resume(pid)
        print('  等启动')
        for _ in range(14):
            time.sleep(2)
    else:
        session = dev.attach(mm[0].pid)

    flat = []
    st = {'ready': None}

    def on_message(msg, data):
        if msg['type'] == 'send':
            p = msg['payload']
            k = p.get('kind')
            if k == 'log':
                print('  [dev] %s' % p['msg'])
            elif k == 'ready':
                st['ready'] = p.get('ok')
            elif k == 'flat':
                flat.extend(p['flat'])
        else:
            print('  [err] %r' % (msg.get('description', msg)))

    script = session.create_script(JS)
    script.on('message', on_message)
    script.load()
    for _ in range(20):
        time.sleep(0.5)
        if st['ready'] is not None:
            break
    if not st['ready']:
        print('  ❌ 失败')
        session.detach()
        return
    print('  ✅ 就绪')

    # 清空进聊天前的流量
    time.sleep(0.5)
    flat.clear()

    print()
    print('=== 导航到 %r ===' % TARGET)
    xml = V.goto_list(verbose=False)
    entered = False
    if v_classify(xml) == 'wechat_list':
        lst = V.parse_list(xml)
        tgt = next((r for r in lst if r['name'] == TARGET), None)
        if tgt:
            print('  找到 %r 预览=%r' % (tgt['name'], (tgt['preview'] or '')[:40]))
            if V.click_row(xml, tgt):
                xml2, ok = V.wait_for(
                    lambda x: v_classify(x) == 'wechat_chat',
                    timeout=3.0, wait_first=1.2)
                entered = v_classify(xml2) == 'wechat_chat'
        else:
            print('  ❌ 列表里无 %r' % TARGET)
            print('     有: %r' % [r['name'] for r in lst])
    print('  进入: %s' % entered)

    print()
    print('=== 滚屏加载历史 ===')
    for i in range(5):
        if v_classify(v_dump()) != 'wechat_chat':
            break
        v_su('input swipe 540 1400 540 800 450')
        print('    下滚 %d（单元格 %d）' % (i + 1, len(flat)))
        time.sleep(1.8)

    # 回滚到最新
    for _ in range(5):
        v_su('input swipe 540 800 540 1400 300')
        time.sleep(0.8)

    time.sleep(3)
    session.detach()

    print()
    print('=' * 60)
    print('单元格: %d' % len(flat))

    def cs(c):
        if c['t'] == 's':
            try:
                return bytes(c['v']).decode('utf-8', errors='replace')
            except Exception:  # noqa: BLE001
                return None
        return str(c['v'])

    # ---------- 提取消息 ----------
    MSG_HEAD = re.compile(
        r'^(wxid_[a-z0-9]+|\d+@chatroom|filehelper):\s*\n?(.*)$', re.S)

    msgs = []
    seen = set()

    for i, c in enumerate(flat):
        content = cs(c)
        if not content:
            continue
        m = MSG_HEAD.match(content.strip())
        if not m:
            continue

        sender = m.group(1)
        body = m.group(2).strip()
        if not body or len(body) > 3000:
            continue

        key = (sender, body)
        if key in seen:
            continue
        seen.add(key)

        # 向前回溯找时间戳（10 位数字，在合理范围内）
        ts = None
        for j in range(i - 1, max(-1, i - 60), -1):
            v = cs(flat[j])
            if not v or not v.isdigit():
                continue
            if len(v) == 10 and 1_500_000_000 < int(v) < 2_000_000_000:
                ts = int(v)
                break

        msgs.append({
            'order': len(msgs),
            'sender': sender,
            'svrTime': ts,
            'content': body,
            'type': 'xml' if body.startswith('<') else 'text',
        })

    print('消息: %d 条' % len(msgs))
    with_ts = sum(1 for m in msgs if m['svrTime'])
    print('有时间戳: %d' % with_ts)
    print()

    for m in msgs[:30]:
        tstr = '?'
        if m['svrTime']:
            tstr = time.strftime('%m-%d %H:%M:%S',
                                 time.localtime(m['svrTime']))
        print('  [%2d] %s  %-20s %r'
              % (m['order'] + 1, tstr, m['sender'][:18], m['content'][:45]))

    out = {
        'target': TARGET,
        'entered': entered,
        'count': len(msgs),
        'with_timestamp': with_ts,
        'messages': msgs,
    }
    out_path = str(Path(__file__).parent) + r'\android_messages.json'
    with open(out_path, 'w', encoding='utf-8') as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    print()
    print('保存: %s' % out_path)

    # TXT
    txt = str(Path(__file__).parent) + r'\%s_android.txt' % TARGET
    with open(txt, 'w', encoding='utf-8') as f:
        f.write('# 会话: %s\n' % TARGET)
        f.write('# 来源: Android Frida hook\n')
        f.write('# 消息: %d 条\n' % len(msgs))
        f.write('# 导出: %s\n\n' % time.strftime('%Y-%m-%d %H:%M:%S'))
        for m in msgs:
            ts = ''
            if m['svrTime']:
                ts = '[%s] ' % time.strftime('%m-%d %H:%M',
                                             time.localtime(m['svrTime']))
            if m['type'] == 'xml':
                f.write('%s%s: [XML消息]\n' % (ts, m['sender']))
            else:
                f.write('%s%s: %s\n' % (ts, m['sender'], m['content']))
    print('TXT: %s' % txt)


if __name__ == '__main__':
    main()
