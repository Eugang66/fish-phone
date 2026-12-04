from pathlib import Path
"""最终版：hook_exact 的成功逻辑 + send_v12 的正确导航。

成功要素（来自 hook_exact.py）：
  - 只 hook sqlite3_column_text
  - 在 onLeave 里主动调 column_bytes 拿长度
  - readByteArray(n) 精确读取
  - 不过滤 SQL（全记）

缺失的一环：
  hook_exact 没有导航到聊天页
  → 抓的是会话列表，不是消息

修正：
  在 hook 注入后，用 send_v12 进目标会话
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
TARGET = '目标会话'


def msg_type(content):
    """判定消息类型。

    为什么在 hook 层生成（D-4）：
        fuse.py 要读 m['type']，但 hook 原来只存 sender + content，
        实测报 KeyError: 'type'。

        放在 hook 层是因为只有这里拿得到原始 content。
        clean_final.py 原来自己有一份 xml_type()，现在复用这个，
        避免两处判定逻辑哪天改了一边就不一致。

    返回：text / image / emoji / appmsg / system / voip / xml
    """
    if not content or not content.startswith('<'):
        return 'text'
    if '<img' in content:
        return 'image'
    if '<emoji' in content:
        return 'emoji'
    if '<appmsg' in content:
        return 'appmsg'
    if '<sysmsg' in content:
        return 'system'
    if '<voip' in content:
        return 'voip'
    return 'xml'

# 完全复制 hook_exact.py 的 JS（已验证有效）
JS = r'''
function log(m) { send({ kind: 'log', msg: m }); }

var mods = Process.enumerateModules();
var wcdb = mods.filter(function(m) {
    return m.name.toLowerCase().indexOf('wcdb') !== -1;
});

if (wcdb.length === 0) {
    send({ kind: 'ready', ok: false });
} else {
    var m = wcdb[0];
    var exps = m.enumerateExports();
    var byName = {};
    exps.forEach(function(e) { byName[e.name] = e.address; });
    log('模块: ' + m.name);

    var columnBytes = byName['sqlite3_column_bytes']
        ? new NativeFunction(byName['sqlite3_column_bytes'], 'int', ['pointer','int'])
        : null;

    var outN = 0;
    var MAX_OUT = 60000;

    if (byName['sqlite3_column_text']) {
        Interceptor.attach(byName['sqlite3_column_text'], {
            onEnter: function(args) {
                this.stmt = args[0];
                this.col = args[1].toInt32();
            },
            onLeave: function(retval) {
                if (retval.isNull()) return;
                if (outN >= MAX_OUT) return;

                var n = 0;
                if (columnBytes) {
                    try { n = columnBytes(this.stmt, this.col); } catch(e) { n = 0; }
                }

                if (n <= 0 || n > 16384) {
                    try {
                        var s = retval.readCString(512);
                        if (s && s.length > 0) {
                            outN++;
                            send({ kind: 'str', n: outN, v: s });
                        }
                    } catch(e) {}
                    return;
                }

                outN++;
                try {
                    var bytes = retval.readByteArray(n);
                    send({ kind: 'val', n: outN, len: n, col: this.col }, bytes);
                } catch(e) {}
            }
        });
        log('HOOKED column_text');
    }

    // 也 hook int 拿时间戳（不参与消息提取，只做补充）
    var intMap = {};
    if (byName['sqlite3_column_int']) {
        Interceptor.attach(byName['sqlite3_column_int'], {
            onEnter: function(args) {
                this.stmt = args[0]; this.col = args[1].toInt32();
            },
            onLeave: function(retval) {
                // 记录 (stmt,col) -> value，用于和时间戳配对
                var k = this.stmt.toString() + '_' + this.col;
                intMap[k] = retval.toInt32();
            }
        });
        log('HOOKED int');
    }

    if (byName['sqlite3_prepare_v2']) {
        Interceptor.attach(byName['sqlite3_prepare_v2'], {
            onEnter: function(args) {
                try {
                    var sql = args[1].readCString(1024);
                    if (sql && sql.length > 10) {
                        var low = sql.toLowerCase();
                        if (low.indexOf('content') !== -1) {
                            send({ kind: 'sql', sql: sql.substring(0, 500) });
                        }
                    }
                } catch(e) {}
            }
        });
        log('HOOKED prepare_v2');
    }

    send({ kind: 'ready', ok: true });
}
'''


def main():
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

    vals = []
    cstrs = []
    sqls = []
    st = {'ready': None}

    def on_message(msg, data):
        if msg['type'] == 'send':
            p = msg['payload']
            k = p.get('kind')
            if k == 'log':
                print('  [dev] %s' % p['msg'])
            elif k == 'ready':
                st['ready'] = p.get('ok')
            elif k == 'sql':
                sqls.append(p['sql'])
            elif k == 'val':
                if data:
                    try:
                        s = data.decode('utf-8', errors='replace')
                        vals.append(s)
                    except Exception:  # noqa: BLE001
                        pass
            elif k == 'str':
                cstrs.append(p['v'])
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

    # ---------- 用 send_v12 导航 ----------
    print()
    print('=== 导航到 %r ===' % TARGET)
    xml = V.goto_list(verbose=True)
    print('  列表: %s' % v_classify(xml))

    entered = False
    if v_classify(xml) == 'wechat_list':
        lst = V.parse_list(xml)
        tgt = next((r for r in lst if r['name'] == TARGET), None)
        if tgt:
            print('  目标: %r 预览=%r' % (tgt['name'], tgt['preview']))
            if V.click_row(xml, tgt):
                xml2, ok = V.wait_for(
                    lambda x: v_classify(x) == 'wechat_chat',
                    timeout=3.0, wait_first=1.2)
                entered = v_classify(xml2) == 'wechat_chat'
                print('  进入: %s' % entered)
        else:
            print('  ❌ 列表无 %r，有: %r'
                  % (TARGET, [r['name'] for r in lst]))

    if not entered:
        print('  ⚠ 未进聊天页，抓到的会是列表数据')

    # ---------- 滚屏加载历史 ----------
    print()
    print('=== 滚屏 ===')
    for i in range(5):
        cur = v_classify(v_dump())
        if cur != 'wechat_chat':
            print('  当前 %s，停止' % cur)
            break
        v_su('input swipe 540 1400 540 800 450')
        print('    下滚 %d（值=%d）' % (i + 1, len(vals)))
        time.sleep(2.0)

    print()
    for i in range(6):
        time.sleep(1)
        print('    %d 秒  值=%d' % (i + 1, len(vals)))

    session.detach()

    print()
    print('=' * 60)
    print('精确值: %d  兜底值: %d  SQL: %d'
          % (len(vals), len(cstrs), len(sqls)))

    # 提取消息
    MSG_RE = re.compile(r'^(wxid_[a-z0-9]+|\d+@chatroom):\s*\n(.+)$', re.S)
    msgs = []
    seen = set()
    for v in vals:
        m = MSG_RE.match(v.strip())
        if not m:
            continue
        sender, content = m.group(1), m.group(2).strip()
        if not content or len(content) > 2000:
            continue
        key = (sender, content)
        if key in seen:
            continue
        seen.add(key)
        msgs.append({
            'sender': sender,
            'content': content,
            'type': msg_type(content),      # D-4：fuse 要读这个字段
        })

    print('消息: %d 条' % len(msgs))
    print()
    for i, m in enumerate(msgs[:40]):
        print('  [%2d] %-22s %r'
              % (i + 1, m['sender'][:20], m['content'][:60]))

    # 保存
    out = {
        'source': 'frida_hook_column_text',
        'target': TARGET,
        'entered_chat': entered,
        'messages': msgs,
        'raw_count': len(vals),
        'sqls': sqls[:10],
    }
    out_path = str(Path(__file__).parent) + r'\android_messages.json'
# D-3：原来是 chat_final.json，但 fuse.py 读的是 android_messages.json，
# 两个名字对不上导致管线跑不通。改成 fuse 期望的名字。
    with open(out_path, 'w', encoding='utf-8') as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    print()
    print('保存: %s' % out_path)


if __name__ == '__main__':
    main()
