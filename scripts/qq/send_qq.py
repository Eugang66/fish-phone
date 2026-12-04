"""QQ 版发送实现。

从微信移植，改动只有「页面结构」这一层。

========= 微信 vs QQ 对照（实测）=========

元素          微信                     QQ
--------------------------------------------------------
会话行        kbq(View)                aua(RelativeLayout)
会话名        kbq.text                 aua.content-desc 拆分
                            或 371(聊天页标题)
预览          ht5.text                 aua.content-desc 拆分
消息发送者    brc                      mjq
消息内容      bkl                      mjn
输入框        EditText(无id)           input
发送按钮      无id, text='发送'        send_btn, text='发送'
返回按钮      无id                      ivTitleBtnLeft
底部 tab      「通讯录/发现/我」        kbi (消息/频道/联系人/动态)
搜索          —                        z9v

========= 完全相同的部分（复用）=========

1. ADBKeyboard 广播输入          ← 输入法与 App 无关
2. root input tap 点击
3. ADB_CLEAR_TEXT 清空
4. 输入法面板出现在 y>2100，会吞掉第一次返回  ← 系统行为
5. dump 失败重连、屏幕休眠唤醒
6. 位置区分校验（输入区 vs 消息区）
7. burst 模式缓存坐标

========= 关键发现 =========

QQ 会话行的 content-desc 长这样：
    '群聊A, ,成员辛: [动画表情],11/17'
字段用 ', ,' 分隔：会话名 / (空) / 预览 / 时间

QQ 聊天页有标题 371 显示会话名，比微信好——
微信聊天页标题是自绘的，读不到。
"""

from __future__ import annotations
import os

import base64
import re
import subprocess
import sys
import time

sys.path.insert(0, str(__import__('pathlib').Path(__file__).parent))
sys.stdout.reconfigure(encoding='utf-8')

import uiautomator2 as u2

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
ATTR = re.compile(r'([\w-]+)="([^"]*)"')

QQ_PKG = 'com.tencent.mobileqq'

# QQ 页面特征（实测）
ID_LIST_ROW = 'aua'        # 会话行
ID_TAB = 'kbi'             # 底部 tab
ID_SEARCH = 'z9v'          # 搜索框
ID_INPUT = 'input'         # 输入框
ID_SEND = 'send_btn'       # 发送按钮
ID_TITLE = '371'           # 聊天页标题（会话名）
ID_BACK = 'ivTitleBtnLeft'  # 返回按钮
ID_SENDER = 'mjq'          # 消息发送者
ID_MSG = 'mjn'             # 消息内容

IME_ZONE_Y = 2100
IME_MARKERS = ('ADB Keyboard', 'ADBKeyboard', '输入法', '键盘')

T = {}
_conn = {'dev': None}


def tick(k, t0):
    T.setdefault(k, []).append((time.perf_counter() - t0) * 1000)


def su(cmd, timeout=30):
    return subprocess.run([ADB, '-s', SERIAL, 'shell', f'su -c "{cmd}"'],
                          capture_output=True, timeout=timeout,
                          encoding='utf-8', errors='replace')


def dev():
    if _conn['dev'] is None:
        _conn['dev'] = u2.connect(SERIAL)
    return _conn['dev']


def ensure_awake():
    r = su('dumpsys power 2>/dev/null | grep -m1 mWakefulness=')
    out = (r.stdout or '') + (r.stderr or '')
    if 'Asleep' in out:
        su('input keyevent KEYCODE_WAKEUP')
        time.sleep(0.6)
        return True
    return False


def dump(retries=2):
    last = None
    for _ in range(retries + 1):
        try:
            t0 = time.perf_counter()
            x = dev().dump_hierarchy()
            if not x or len(x) < 200:
                ensure_awake()
                time.sleep(0.5)
                x = dev().dump_hierarchy()
            tick('dump', t0)
            return x
        except Exception as exc:  # noqa: BLE001
            last = exc
            print('    [dump 失败] %r' % (str(exc)[:50],))
            su('pkill -f uiautomator')
            time.sleep(0.8)
            _conn['dev'] = None
    raise RuntimeError('dump 失败: %r' % last)


def nodes(xml):
    out = []
    for m in re.finditer(r'<node ([^>]+?)/?>', xml, re.S):
        a = dict(ATTR.findall(m.group(1)))
        b = re.match(r'\[(\d+),(\d+)\]\[(\d+),(\d+)\]', a.get('bounds', ''))
        if b:
            out.append({
                'text': a.get('text', ''),
                'desc': a.get('content-desc', ''),
                'cls': a.get('class', ''),
                'rid': a.get('resource-id', '').split('/')[-1],
                'clickable': a.get('clickable') == 'true',
                'bounds': tuple(int(v) for v in b.groups()),
            })
    return out


def by_id(ns, rid):
    return [n for n in ns if n['rid'] == rid]


def classify(xml):
    """QQ 页面分类（用 id 集合，不重叠）。"""
    if f'{QQ_PKG}:id/' not in xml:
        return 'not_qq'
    if f'{QQ_PKG}:id/{ID_INPUT}' in xml:
        return 'qq_chat'
    if f'{QQ_PKG}:id/{ID_LIST_ROW}' in xml:
        return 'qq_list'
    if f'{QQ_PKG}:id/{ID_TAB}' in xml:
        return 'qq_list'
    return 'qq_other'


def ime_visible(xml):
    for n in nodes(xml):
        if n['bounds'][1] < IME_ZONE_Y:
            continue
        blob = n['text'] + n['desc']
        for mk in IME_MARKERS:
            if mk in blob:
                return True, blob
    return False, None


def wait_for(cond, timeout=2.0, interval=0.2, wait_first=0.3):
    if wait_first > 0:
        time.sleep(wait_first)
    deadline = time.monotonic() + timeout
    last = ''
    while True:
        xml = dump()
        last = xml
        if cond(xml):
            return xml, True
        if time.monotonic() >= deadline:
            return last, False
        time.sleep(interval)


def goto_list(verbose=True):
    """返回 QQ 会话列表。

    复用微信的逻辑：输入法在时，第一次返回只收它。
    这条已在 QQ 上验证过 —— 行为完全一致。
    """
    xml = dump()
    k = classify(xml)
    if verbose:
        print('    [probe] %s' % k)
    if k == 'qq_list':
        return xml

    if k == 'not_qq':
        su(f'monkey -p {QQ_PKG} -c android.intent.category.LAUNCHER 1')
        xml, _ = wait_for(lambda x: classify(x) in ('qq_list', 'qq_chat'),
                          timeout=8.0, wait_first=2.5)
        if classify(xml) == 'qq_list':
            return xml
        if classify(xml) == 'qq_chat':
            k = 'qq_chat'
        else:
            return xml

    # 输入法在 → 先收它（微信的经验，QQ 已验证一致）
    if k == 'qq_chat':
        has_ime, marker = ime_visible(xml)
        if has_ime:
            if verbose:
                print('    [ime] 输入法在 (%r)，先收它' % marker)
            su('input keyevent 4')
            xml, ok = wait_for(lambda x: not ime_visible(x)[0],
                               timeout=1.2, wait_first=0.45)
            if verbose:
                print('    [ime] 收起%s' % ('成功' if ok else '失败'))
            if classify(xml) == 'qq_list':
                return xml

    for i in range(3):
        su('input keyevent 4')
        xml, ok = wait_for(lambda x: classify(x) == 'qq_list',
                           timeout=1.8, wait_first=0.35)
        k = classify(xml)
        if verbose:
            print('    [back %d] %s' % (i + 1, k))
        if k == 'qq_list':
            return xml
        if k == 'not_qq':
            su(f'monkey -p {QQ_PKG} -c android.intent.category.LAUNCHER 1')
            xml, _ = wait_for(lambda x: classify(x) == 'qq_list',
                              timeout=8.0, wait_first=2.5)
            if classify(xml) == 'qq_list':
                return xml
        has_ime, _ = ime_visible(xml)
        if has_ime:
            su('input keyevent 4')
            xml, _ = wait_for(lambda x: not ime_visible(x)[0],
                              timeout=1.2, wait_first=0.45)

    return xml


def parse_list(xml):
    """解析 QQ 会话列表。

    QQ 的会话行是 aua(RelativeLayout)，其 content-desc 包含全部信息：
        '群聊A, ,成员辛: [动画表情],11/17'
    格式：名字, ,预览,时间   （中间两个逗号之间是空的）

    注意：不能简单 split(',')，因为预览里可能有逗号。
    策略：找第一个 ', ,' 之前的作为名字；
          最后一个 ',' 之后的作为时间；
          中间部分是预览。
    """
    ns = nodes(xml)
    rows = []
    for n in by_id(ns, ID_LIST_ROW):
        blob = (n['desc'] or n['text']).strip()
        if not blob:
            continue
        name = blob
        preview = None
        stamp = None

        # 拆分：'名字, ,预览,时间'
        parts = blob.split(', ,')
        if len(parts) >= 2:
            name = parts[0].strip()
            rest = ', ,'.join(parts[1:])
            # 时间在最后一个逗号后
            m = re.match(r'^(.*),([^,]+)$', rest)
            if m:
                preview = m.group(1).strip()
                stamp = m.group(2).strip()
            else:
                preview = rest.strip()
        else:
            # 没有 ', ,' 分隔，只取第一段
            name = blob.split(',')[0].strip()

        rows.append({
            'name': name,
            'preview': preview,
            'time': stamp,
            'y': n['bounds'][1],
            'bounds': n['bounds'],
            'clickable': n['clickable'],
        })
    return rows


def click_row(xml, row):
    """点会话行。QQ 的 aua 本身 clickable=True，直接点它。"""
    ns = nodes(xml)
    y = row['y']
    # 优先用 aua 本身
    for n in by_id(ns, ID_LIST_ROW):
        if n['bounds'][1] == y and n['clickable']:
            b = n['bounds']
            t0 = time.perf_counter()
            su(f'input tap {(b[0]+b[2])//2} {(b[1]+b[3])//2}')
            tick('tap', t0)
            return True
    # 兜底：找包含该 y 的可点击节点
    cands = [n for n in ns if n['clickable']
             and n['bounds'][1] <= y <= n['bounds'][3]
             and (n['bounds'][2] - n['bounds'][0]) > 432]
    if not cands:
        return False
    cands.sort(key=lambda n: (n['bounds'][3] - n['bounds'][1]) *
               (n['bounds'][2] - n['bounds'][0]))
    b = cands[0]['bounds']
    su(f'input tap {(b[0]+b[2])//2} {(b[1]+b[3])//2}')
    return True


def chat_info(xml):
    ns = nodes(xml)
    title = by_id(ns, ID_TITLE)
    inp = by_id(ns, ID_INPUT)
    send = by_id(ns, ID_SEND)

    senders = sorted((n['bounds'][1], n['text'] or n['desc'])
                     for n in by_id(ns, ID_SENDER) if (n['text'] or n['desc']).strip())
    msgs = sorted((n['bounds'][1], n['text'] or n['desc'])
                  for n in by_id(ns, ID_MSG) if (n['text'] or n['desc']).strip())

    return {
        'title': title[0]['text'] if title else None,
        'edit': inp[0] if inp else None,
        'send': send[0] if send else None,
        'senders': [t for _, t in senders],
        'msgs': msgs,
        'input_top': inp[0]['bounds'][1] if inp else None,
    }


def clean(s):
    return (s or '').replace('&#10;', '').replace('\n', '').replace('\u200b', '').strip()


def box_text(xml):
    i = chat_info(xml)
    return clean(i['edit']['text']) if i['edit'] else ''


def send(target: str, msg: str, dry=False, verbose=True) -> bool:
    """发一条消息到指定 QQ 会话。"""
    t_all = time.perf_counter()

    def log(*a):
        if verbose:
            print(*a)

    if ensure_awake():
        log('  [wake] 屏幕原本休眠，已唤醒')

    log('=== 1. 回列表 ===')
    xml = goto_list(verbose=verbose)
    if classify(xml) != 'qq_list':
        log('  ❌ 到不了列表 (当前 %s)' % classify(xml))
        return False

    rows = parse_list(xml)
    log('  会话行 %d 个:' % len(rows))
    for r in rows[:8]:
        log('    %-16r 预览=%-24r %s' % (r['name'][:14],
                                        (r['preview'] or '')[:22],
                                        r['time'] or ''))

    row = next((r for r in rows if r['name'] == target), None)
    if not row:
        log('  ❌ 无精确匹配 %r，当前: %r' % (target, [r['name'] for r in rows]))
        return False
    log('  ✓ %r 预览=%r' % (row['name'], row['preview']))

    log('')
    log('=== 2. 进会话 ===')
    if not click_row(xml, row):
        log('  ❌ 点击失败')
        return False
    xml, _ = wait_for(lambda x: classify(x) == 'qq_chat', timeout=3.0, wait_first=1.0)
    if classify(xml) != 'qq_chat':
        log('  ❌ 没进聊天页')
        return False

    info = chat_info(xml)
    if not info['edit']:
        log('  ❌ 没有输入框')
        return False
    log('  ✓ 聊天页标题=%r 发送者=%r' % (info['title'], info['senders'][-3:] or '(无)'))

    # 身份强确认：QQ 有标题，直接比对
    if info['title'] and target not in info['title']:
        log('  ⚠ 标题 %r 与目标 %r 不符，中止' % (info['title'], target))
        return False

    log('')
    log('=== 3. 输入 ===')
    b = info['edit']['bounds']
    t0 = time.perf_counter()
    su(f'input tap {(b[0]+b[2])//2} {(b[1]+b[3])//2}')
    tick('tap', t0)
    t0 = time.perf_counter()
    su('am broadcast -a ADB_CLEAR_TEXT')
    tick('clear', t0)
    t0 = time.perf_counter()
    su(f'am broadcast -a ADB_INPUT_B64 --es msg '
       f'{base64.b64encode(msg.encode()).decode()}')
    tick('type', t0)

    xml, _ = wait_for(lambda x: msg in box_text(x), timeout=2.0, wait_first=0.15)
    box = box_text(xml)
    if msg not in box:
        log('  ❌ 输入失败: %r' % box)
        return False
    log('  ✓ 输入: %r' % box)

    if dry:
        su('am broadcast -a ADB_CLEAR_TEXT')
        log('  (dry run)')
        return True

    log('')
    log('=== 4. 发送 ===')
    # 重新取一次（输入后按钮可能位移）
    info = chat_info(xml)
    btn = info['send']
    if btn:
        bb = btn['bounds']
        t0 = time.perf_counter()
        su(f'input tap {(bb[0]+bb[2])//2} {(bb[1]+bb[3])//2}')
        tick('tap', t0)
        log('  ✓ 点 send_btn %s' % (bb,))
    else:
        log('  ⚠ 无 send_btn，回车')
        su('input keyevent 66')

    xml, _ = wait_for(lambda x: not box_text(x), timeout=2.0, wait_first=0.35)

    info = chat_info(xml)
    box_now = box_text(xml)
    itop = (info['input_top'] or 2248 * 7 // 8) - 40
    in_msg = [(y, t) for y, t in info['msgs'] if msg in t and y < itop]

    log('  输入框: %r' % box_now)
    log('  消息区命中: %d' % len(in_msg))
    for y, t in in_msg:
        log('    %r y=%d < %d' % (t[:24], y, itop))

    ok = bool(in_msg) and not box_now
    log('')
    log('%s 总耗时 %.0f ms' % ('✅ 已发送' if ok else '❌ 未确认',
                               (time.perf_counter() - t_all) * 1000))
    return ok


if __name__ == '__main__':
    target = sys.argv[1] if len(sys.argv) > 1 else '目标会话'
    msg = sys.argv[2] if len(sys.argv) > 2 else 'QQ测试'
    dry = '--dry' in sys.argv
    ok = send(target, msg, dry=dry)
    print()
    for k, v in T.items():
        print('  %-6s %6.0f ms (n=%d)' % (k, sum(v) / len(v), len(v)))
    sys.exit(0 if ok else 1)
