"""v12：修正「输入法收起后，是否还需要再按返回」的判断。

v11 的问题：
    [ime] 输入法在 → 按返回
    [back 1] wechat_chat      ← 输入法收起了，但页面没变，我当成失败
    [back 2] wechat_list      ← 又多按一次

真相：
    第一次返回只收输入法（页面不变）
    第二次返回才退页面

所以「输入法在」时，必须预期「第一次返回不改变页面」，
而不是把它当失败。

正确流程：
    if 输入法在:
        按返回                      # 收输入法
        确认输入法消失（不要求页面变）
    按返回                          # 退页面
    确认到列表

这样最多 2 次返回，且不会多按。
"""

import os
import base64
import re
import subprocess
import sys
import time

sys.path.insert(0, str(__import__('pathlib').Path(__file__).parent))
sys.stdout.reconfigure(encoding='utf-8')

# uiautomator2 是核心依赖，但缺了不该吐 traceback。
# AI 看到 traceback 会以为是仓库坏了；看到「缺依赖 + 怎么装」才知道该做什么。
# 退出码 2 = 运行失败/环境问题，符合 AGENTS.md 里的契约。
try:
    import uiautomator2 as u2
except ImportError:
    # 注意：SystemExit(code, msg) 是错的 —— 它会把 (code, msg) 当成消息打印，
    # 退出码仍是 1。必须分开写：先 print，再 sys.exit。
    print('\n缺少依赖 uiautomator2。\n'
          '\n  安装：python -m pip install uiautomator2\n'
          '  装完再跑：python scripts/check_env.py\n'
          '\n  只有「读完整历史」那条路才需要 frida，本脚本不需要。\n')
    sys.exit(2)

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
    """校验设备序列号，缺了立刻给指引。

    什么时候调用：
        在真正要连设备的地方（dev()）调，不在模块加载时调。

    为什么不在模块加载时调：
        那样会先抱怨「没配序列号」，再抱怨「没给参数」。
        参数都没给的时候，环境提示是噪音 —— 应该先说用法。
    """
    if not SERIAL or '<' in SERIAL or '你的' in SERIAL:
        print('\n未配置设备序列号。\n'
              '\n  1. 插上手机，运行：adb devices\n'
              '  2. 拿到第一列（形如 你的序列号）\n'
              '  3. 设置环境变量：\n'
              '       PowerShell:  $env:FISH_PHONE_SERIAL = "那个值"\n'
              '       bash:        export FISH_PHONE_SERIAL=那个值\n'
              '\n  也可以先跑 python scripts/check_env.py 看缺什么。\n')
        sys.exit(2)


# 设环境变量：$env:FISH_PHONE_SERIAL = 'adb devices 里那个'
# 或用参数传入。这里是默认值，别人拿到代码要先改这个。
ATTR = re.compile(r'([\w-]+)="([^"]*)"')

IME_MARKERS = ('ADB Keyboard', 'ADBKeyboard', 'InputMethod', '输入法')
IME_ZONE_Y = 2100

T = {}
_conn = {'dev': None}


def tick(k, t0):
    T.setdefault(k, []).append((time.perf_counter() - t0) * 1000)


def su(cmd, timeout=30):
    return subprocess.run([ADB, '-s', SERIAL, 'shell', f'su -c "{cmd}"'],
                          capture_output=True, timeout=timeout,
                          encoding='utf-8', errors='replace')


def ensure_awake():
    """确保屏幕亮着。

    实测：屏幕休眠时 dump 返回空 XML，mCurrentFocus=null，
    所有操作都会失败。这是长跑时最容易撞到的问题之一
    （设备自动息屏，尤其是我在等用户回复的间隙）。

    注意：keyevent 212 是 KEYCODE_WAKEUP，不需要 root 也能用，
    但这里统一走 root，避免个别 ROM 的权限差异。
    """
    _require_serial()
    r = su('dumpsys power 2>/dev/null | grep -m1 mWakefulness=')
    out = (r.stdout or '') + (r.stderr or '')
    if 'Asleep' in out:
        su('input keyevent KEYCODE_WAKEUP')
        time.sleep(0.6)
        return True
    return False


def dev():
    _require_serial()          # 真正要连设备时才检查，见上面的说明
    if _conn['dev'] is None:
        _conn['dev'] = u2.connect(SERIAL)
    return _conn['dev']


def dump(retries=2):
    last = None
    for _ in range(retries + 1):
        try:
            t0 = time.perf_counter()
            x = dev().dump_hierarchy()
            # 空 XML 通常意味着屏幕休眠或界面混乱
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
                # hint 是控件的「占位提示文案」。空输入框时微信会把 hint
                # 写进 text（实测：text 和 hint 都是 '可按住 转文字'）。
                # 必须单独拿出来，否则「空输入框」会被读成一个有内容的框。
                'hint': a.get('hint', ''),
                # content-desc 是头像节点的关键信息（形如「联系人B头像」），
                # 用来判断「这条消息是谁发的」。以前没解析，所以听不出说话人。
                'desc': a.get('content-desc', ''),
                'cls': a.get('class', ''),
                'rid': a.get('resource-id', ''),
                'clickable': a.get('clickable') == 'true',
                'bounds': tuple(int(v) for v in b.groups()),
            })
    return out


def classify(xml):
    if 'com.tencent.mm:id/' not in xml:
        return 'not_wechat'
    if 'android.widget.EditText' in xml:
        return 'wechat_chat'
    if 'com.tencent.mm:id/kbq' in xml:
        return 'wechat_list'
    if '微信(' in xml or '通讯录' in xml:
        return 'wechat_list'
    return 'wechat_other'


def ime_visible(xml):
    for n in nodes(xml):
        if n['bounds'][1] < IME_ZONE_Y:
            continue
        for marker in IME_MARKERS:
            if marker in n['text']:
                return True, n['text']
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
    """返回会话列表。

    关键修正：输入法在时，第一次返回不改变页面是正常的，
    不当成失败，而是「收输入法成功」。
    """
    xml = dump()
    k = classify(xml)
    if verbose:
        print('    [probe] %s' % k)
    if k == 'wechat_list':
        return xml

    if k == 'not_wechat':
        su('am start -n com.tencent.mm/.ui.LauncherUI')
        xml, _ = wait_for(lambda x: classify(x) in ('wechat_list', 'wechat_chat'),
                          timeout=3.0, wait_first=1.5)
        if classify(xml) == 'wechat_list':
            return xml

    # 第 0 步：如果输入法在，先单独收它
    if k == 'wechat_chat':
        has_ime, marker = ime_visible(xml)
        if has_ime:
            if verbose:
                print('    [ime] 输入法在 (%r)，先收它' % marker)
            su('input keyevent 4')
            xml, ok = wait_for(lambda x: not ime_visible(x)[0],
                               timeout=1.2, wait_first=0.45)
            if verbose:
                print('    [ime] 收起%s' % ('成功' if ok else '失败'))
            k = classify(xml)
            if k == 'wechat_list':
                return xml

    # 现在按返回应该能退页面
    for i in range(3):
        su('input keyevent 4')
        xml, ok = wait_for(lambda x: classify(x) == 'wechat_list',
                           timeout=1.8, wait_first=0.35)
        k = classify(xml)
        if verbose:
            print('    [back %d] %s' % (i + 1, k))
        if k == 'wechat_list':
            return xml
        if k == 'not_wechat':
            su('am start -n com.tencent.mm/.ui.LauncherUI')
            xml, _ = wait_for(lambda x: classify(x) == 'wechat_list',
                              timeout=3.0, wait_first=1.5)
            if classify(xml) == 'wechat_list':
                return xml
        # 如果又冒出输入法，再收一次
        has_ime, _ = ime_visible(xml)
        if has_ime:
            su('input keyevent 4')
            xml, _ = wait_for(lambda x: not ime_visible(x)[0],
                              timeout=1.2, wait_first=0.45)

    return xml


def parse_list(xml):
    ns = nodes(xml)
    heads, times, previews = [], {}, []
    for n in ns:
        rid = n['rid'].split('/')[-1] if n['rid'] else ''
        y, t = n['bounds'][1], n['text'].strip()
        if rid == 'kbq' and t:
            heads.append((y, t))
        elif rid == 'otg' and t:
            times[y] = t
        elif rid == 'ht5' and t:
            previews.append((y, t))
    heads.sort()
    rows = []
    for i, (y, name) in enumerate(heads):
        nxt = heads[i + 1][0] if i + 1 < len(heads) else 10 ** 9
        rows.append({
            'name': name,
            'preview': next((t for py, t in previews if y <= py < nxt), None),
            'y': y,
        })
    return rows


def click_row(xml, row):
    ns = nodes(xml)
    y = row['y']
    cands = [n for n in ns
             if n['clickable'] and n['bounds'][1] <= y <= n['bounds'][3]
             and (n['bounds'][2] - n['bounds'][0]) > 432]
    if not cands:
        return False
    cands.sort(key=lambda n: (n['bounds'][3] - n['bounds'][1]) * (n['bounds'][2] - n['bounds'][0]))
    b = cands[0]['bounds']
    t0 = time.perf_counter()
    su(f'input tap {(b[0]+b[2])//2} {(b[1]+b[3])//2}')
    tick('tap', t0)
    return True


def chat_info(xml):
    ns = nodes(xml)
    msgs = sorted((n['bounds'][1], n['text']) for n in ns
                  if n['rid'].endswith('/bkl') and n['text'].strip())
    senders = sorted((n['bounds'][1], n['text']) for n in ns
                     if n['rid'].endswith('/brc') and n['text'].strip())
    edits = [n for n in ns if 'EditText' in n['cls']]
    return {
        'msgs': msgs,
        'senders': [t for _, t in senders],
        'input_top': edits[0]['bounds'][1] if edits else None,
        'edit': edits[0] if edits else None,
    }


def clean(s):
    return (s or '').replace('&#10;', '').replace('\n', '').replace('\u200b', '').strip()


def box_text(xml):
    """输入框里**真的内容**。空框返回 ''，不是占位提示。

    ★ 这是一个导致「假失败」的坑，务必读这段 ★

    微信的输入框（`bkk`）在空状态下会把 hint 渲染进 text：

        实测 2026-12-07：
            text = '可按住 转文字'
            hint = '可按住 转文字'      ← 同一个字符串

    原来的 `box_text()` 直接返回 text，于是「空框」被读成「有内容」。
    后果是 `ok = bool(in_msg) and not box_now` 里的 `not box_now` 恒为 False，
    **每一条真正发成功的消息都会报 `not_verified`**，而调用方看到它
    就会以为没发出去、重发一条 —— 第三轮「同一句发两遍」就是这么来的。

    为什么不用「硬编码占位符列表」：
        写死 ['可按住 转文字', '按住 说话'] 之类的字面量，
        微信改一个字（加空格、换标点）就失效，而且失效时**静默**。
        我们真正要判断的是「text 是不是只是个提示」，而 hint 属性
        本身就是这个语义 —— 拿它比，换文案也不会坏。

    实测：`text == hint` 时框必空；用户真输了文字，text 会变成输入内容，
    hint 仍是原提示（此时两者不等，正常返回 text）。

    ★ 第二道防线：hint 属性可能根本不在 dump 里 ★
    第四轮测试记录说这个坑「间歇发作，取决于软键盘是否还开着」。
    如果 hint 缺失而我们只看 text == hint，那一次就会退回假失败。
    所以再加一条形状判断：**很短的、带「按住/说话/转文字」这类
    操作提示词的字符串，不可能是我们输入的聊天内容。**
    这是启发式，但方向是安全的 —— 它只会让「空框」更容易被认出来。
    """
    i = chat_info(xml)
    if not i['edit']:
        return ''
    e = i['edit']
    t = clean(e['text'])
    hint = clean(e.get('hint') or '')
    # 第一道：text 等于 hint → 这是提示文案，不是用户输入的内容
    if hint and t == hint:
        return ''
    # 第二道：hint 缺失时，用形状兜底（短 + 含操作提示词）
    if t and len(t) <= 12 and _looks_like_placeholder(t):
        return ''
    return t


# 输入框占位提示的操作词。只用于「hint 属性缺失时」的兜底判断。
_PLACEHOLDER_WORDS = ('按住', '说话', '转文字', '输入', '发送消息')


def _looks_like_placeholder(s):
    """短且含操作提示词 → 像占位文案，不像真实聊天内容。

    宁可漏判（当成有内容），也不要把占位符当成待发送文字 ——
    那是因为后者会导致「假失败 → 重发 → 消息重复」，
    而前者最坏只是多等一次 dump。
    """
    return any(w in s for w in _PLACEHOLDER_WORDS)


def check_input(msg):
    """发送前检查文本里有没有会被微信改写的字符。

    实测（2026-12-03）——关键区分是「全角」还是「半角」：

        半角（ASCII）          全角（中文标点）
        '<'  U+003C → '&lt;'    '＜' U+FF1C → 原样 ✅
        '>'  U+003E → '&gt;'    '＞' U+FF1E → 原样 ✅
        '&'  U+0026 → '&amp;'   '＆' U+FF06 → 原样 ✅
        '"'  U+0022 → 输入框空   '“”' U+201C/D → 原样 ✅
        "'"  U+0027 → 原样      '＇' U+FF07 → 原样 ✅

    为什么人肉打字没这个问题：
        微信输入法打出来的是全角字符，我们程序传的是半角 ASCII。
        看起来一样，码位不同。

    转义不在我们这一侧：
        base64 编码干净、broadcast 传参干净、
        ADBKeyboard 的 dex 里没有任何 escape/html 代码（只有 Base64.decode → commitText）
        → 是微信自己的 InputConnection 对半角 ASCII 做了 HTML 转义

    所以只能在这里拦住。宁可报错，不要静默改写。
    """
    # 半角字符 → 微信会改写成什么
    ESCAPED = {'<': '&lt;', '>': '&gt;', '&': '&amp;'}
    BREAKS = {'"': '会让输入框变空'}

    # 可以替代的全角字符（实测能原样发出去）
    FULLWIDTH = {'<': '＜', '>': '＞', '&': '＆', '"': '＂'}

    bad = [c for c in msg if c in ESCAPED]
    if bad:
        # 逐个字符替换，不要用 str.replace 链式调用 ——
        # 先换 '<' 成 '&lt;' 之后，里面的 '&' 会被下一轮再换成 '&amp;lt;'。
        will = ''.join(ESCAPED.get(c, c) for c in msg)
        fix = ''.join(FULLWIDTH.get(c, c) for c in msg)
        return {
            'safe': False,
            'chars': bad,
            'reason': '半角字符会被微信转义',
            'will_send_as': will,
            'suggestion': fix,
        }

    broken = [c for c in msg if c in BREAKS]
    if broken:
        fix = ''.join(FULLWIDTH.get(c, c) for c in msg)
        return {
            'safe': False,
            'chars': broken,
            'reason': '半角双引号会让输入框变空，发送必然失败',
            'will_send_as': '',
            'suggestion': fix,
        }

    return {'safe': True, 'chars': [], 'reason': '', 'will_send_as': msg,
            'suggestion': None}


def send(target, msg, dry=False, verbose=True, go_home=True, return_info=False,
         force=False):
    """发送一条消息。

    Args:
        target: 会话名，精确匹配。
        msg: 要发的内容。
        dry: 只走到「输入完成」，不点发送。
        verbose: 打印过程。
        go_home: 发送成功后回到会话列表。
        return_info: 返回 dict 而不是 bool。发送流程里带了两次检测，
                     结果通过 dict 交给调用方。
        force: 跳过特殊字符检查。只在明确知道后果时用。

    特殊字符会被微信改写（实测）：
        '<' '>' '&'  →  静默变成 &lt; &gt; &amp;
        '"'          →  输入框清空，发送失败
        所以默认拦下来，避免「看起来发送成功、对方收到乱码」。

    两次检测（对应「发」这一层的职责）：
        检测 1  点发送之前 —— 打字期间到达的消息此刻都在屏幕上
        检测 2  点发送之后 —— 对比差集，找出被自己的消息顶出可视区的
        结果放在 info['missing'] 里，是「需要补的文本」

    为什么检测放在这里：
        发是离「漏读状态」最近的地方。打字那几秒占着前台，
        收的两条通道（列表预览、通知）在这段时间都失效。
        而发送前后本来就要 dump，检测不额外花钱。

    为什么默认回家：
        微信在前台盯着某个聊天页时，那个会话的新消息通知会被微信主动撤回
        （numRemovedByApp，实测确认）。通知通道就收不到了。
        回到列表后前台不是任何聊天页，所有会话的通知都能正常推送。

    为什么不自己按返回：
        goto_list 处理了「输入法面板存在时，第一次返回只收键盘不退页面」
        这个坑（实测：键盘开着时按返回，页面不变）。
    """
    t_all = time.perf_counter()

    def log(*a):
        if verbose:
            print(*a)

    def fail(why):
        """统一的失败返回，保持 return_info 的返回类型一致。"""
        if return_info:
            return {'sent': False, 'missing': [], 'error': why,
                    'before_count': 0, 'after_count': 0, 'gap': False}
        return False

    # ★ 空内容直接拒绝（第六轮 BUG-01，踩在项目铁律上）★
    #
    # 第六轮实测：send('文件传输助手', '') 连着 3 次全部报「✅ 已发送」，
    # 而会话里什么都没有 —— 标准的假成功。
    #
    # 根因在成功判据里：`msg in t`，当 msg 是空串时 `'' in t` **恒为 True**，
    # 于是屏幕上每一条旧消息都算「我刚发的那条」→ in_msg 非空 → 判成功。
    # 整条链上没有一处拦住空串：check_input('') 的 bad 列表是空的，
    # 框是空的又让「框里还留着这句话」这个反向判据也不成立。
    #
    # 为什么在入口拒绝（而不是只加固判据）：
    #   · 微信本身也发不出空消息，这类调用必然是调用方 bug，没有「部分成功」的余地
    #   · 入口拒绝是**正面阻断**：不管后面判据怎么演化，空串进不来
    #   · 判据那边也顺手加固了（in_msg 要求 msg 非空），两层都在
    #
    # 注意这个坑只在**库接口**上暴露：命令行传空串时 PowerShell 会把参数丢掉，
    # 变成「用法错」退出 1。而文档推荐的正是库接口用法 —— 所以危险性更高。
    if not (msg or '').strip():
        log('  ❌ 空内容：微信发不出去，也没法验证')
        log('     这通常是调用方的 bug（变量没取到值 / 拼接出错）。')
        log('     如果确实想测流程，用 --dry 并给一个真文本。')
        return fail('空内容')

    # 发送前先查特殊字符：微信会静默改写，宁可报错也别让对方看到乱码
    if not force:
        chk = check_input(msg)
        if not chk['safe']:
            log('  ❌ 文本含 %r：%s' % (chk['chars'], chk['reason']))
            if chk['will_send_as']:
                log('     对方会看到: %r' % chk['will_send_as'])
            log('     要绕过检查用 force=True')
            return fail('特殊字符: %s' % chk['reason'])

    # 起点检查：屏幕必须亮着
    if ensure_awake():
        log('  [wake] 屏幕原本休眠，已唤醒')

    log('=== 1. 回列表 ===')
    xml = goto_list(verbose=verbose)
    if classify(xml) != 'wechat_list':
        log('  ❌ 到不了列表')
        return fail('到不了列表')
    rows = parse_list(xml)
    row = next((r for r in rows if r['name'] == target), None)
    if not row:
        log('  ❌ 无精确匹配 %r，当前: %r' % (target, [r['name'] for r in rows]))
        return fail('会话不存在')
    log('  ✓ %r 预览=%r' % (row['name'], row['preview']))

    log('')
    log('=== 2. 进会话 ===')
    if not click_row(xml, row):
        log('  ❌ 无可点击容器')
        return fail('点不到会话')
    xml, _ = wait_for(lambda x: classify(x) == 'wechat_chat',
                      timeout=2.5, wait_first=0.85)
    if classify(xml) != 'wechat_chat':
        log('  ❌ 没进聊天页')
        return fail('进不去会话')
    info = chat_info(xml)
    if not info['edit']:
        log('  ❌ 没有输入框')
        return fail('没有输入框')
    log('  ✓ 聊天页，发送者 %r' % (info['senders'][-3:] or '(无)'))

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
    su(f'am broadcast -a ADB_CLEAR_TEXT')        # 双保险：连发两次清空
    tick('clear', t0)
    su(f'am broadcast -a ADB_INPUT_B64 --es msg '
       f'{base64.b64encode(msg.encode()).decode()}')
    tick('type', t0)

    xml, _ = wait_for(lambda x: msg in box_text(x), timeout=2.0, wait_first=0.15)
    box = box_text(xml)
    if msg not in box:
        # ★ 区分「没输进去」和「输进去了但被改写」（第六轮 BUG-04）★
        #
        # 第六轮实测：send(..., 'force验证 a < b', force=True) 报
        # `RESULT=FAIL reason=input_failed`，日志里却明明印着
        #   输入框里是 'force验证 a &lt; b'
        # —— 文字**进去了**，只是微信把 '<' 转义成了 '&lt;'。
        #
        # 但 AGENTS.md 的 reason 契约表写着：
        #   input_failed = 文字没输进去 → 你该做的：查输入法是不是 ADBKeyboard
        # 于是排查者会去查输入法、重装 ADBKeyboard、怀疑连接 ——
        # 而输入法完全正常，真正的原因是被微信改写了。
        # **报错指向错误方向，比直接崩溃更费时间。**
        #
        # 判据很简单：框里有内容、但那内容不是我们给的 → 是被改写，不是没输入。
        # 这和本项目其他地方的纪律一致：**用正面证据区分两种情况**，
        # 不要把所有「不等于期望」都归成一个原因。
        #
        # 顺带记一个对将来有用的发现（第六轮实测确认）：
        #   转义发生在**输入阶段**（commitText 进输入框那一刻），不是发送阶段。
        #   因为第 3 步的输入校验就已经看到 '&lt;' 了，还没点发送。
        if box and box != clean(msg):
            log('  ❌ 输入被改写: 期望 %r，实际 %r' % (msg, box))
            log('     这不是输入法的问题 —— 文字确实进去了，被微信转义了。')
            log('     半角 < > & " 会被微信静默改写；要发原样字符请用全角。')
            return fail('输入被改写')
        log('  ❌ 输入失败: %r' % box)
        log('     输入框是空的 —— 这才是输入法的问题。')
        log('     检查: adb shell ime list -s 里应该有 com.android.adbkeyboard')
        return fail('输入失败')
    log('  ✓ 输入: %r' % box)

    if dry:
        su('am broadcast -a ADB_CLEAR_TEXT')
        log('  (dry run)')
        if go_home:
            _go_home_after(log)
        if return_info:
            return {'sent': True, 'dry': True, 'missing': [],
                    'before_count': 0, 'after_count': 0, 'gap': False}
        return True

    log('')
    log('=== 4. 发送 ===')

    # ---- 检测点 1：点发送之前 ----
    # 此时屏幕上已经是「打字期间到达的全部消息」。
    # 这是整个流程里唯一能看到它们的时刻 —— 发送后自己的消息会把它们顶上去。
    before_send = _snapshot_msgs(xml)
    log('  [检测1] 发送前屏幕上有 %d 条' % len(before_send))

    btn = next((n for n in nodes(xml) if n['text'].strip() == '发送'), None)
    if btn:
        b = btn['bounds']
        t0 = time.perf_counter()
        su(f'input tap {(b[0]+b[2])//2} {(b[1]+b[3])//2}')
        tick('tap', t0)
    else:
        su('input keyevent 66')

    xml, _ = wait_for(lambda x: not box_text(x), timeout=2.0, wait_first=0.3)

    info = chat_info(xml)
    box_now = box_text(xml)
    itop = (info['input_top'] or 2248 * 7 // 8) - 40
    # ★ msg 必须非空（第六轮 BUG-01 加固）★
    #
    # 入口已经拒绝了空串，这里再挡一次是**纵深防御**：
    # `msg in t` 在 msg == '' 时恒为 True，是典型的「恒真判据」。
    # 将来如果有人绕过入口直接调内部函数、或者 msg 被前面的逻辑清空，
    # 这一层仍然不会把它判成成功。判据自己必须站得住，不能只靠上游。
    in_msg = [(y, t) for y, t in info['msgs']
              if msg and msg in t and y < itop]

    log('  输入框: %r' % box_now)
    log('  消息区命中: %d' % len(in_msg))
    for y, t in in_msg:
        log('    %r y=%d < %d' % (t[:24], y, itop))

    # ---- 成功判据 ----
    #
    # ★ 主判据是「我刚发的这条出现在消息区」，输入框只作辅助 ★
    #
    # 为什么不能反过来（第四轮测试的教训，见假设 25）：
    #   输入框为空时 text 可能是 hint 文案（'可按住 转文字'），
    #   而且这个文案**出不出现取决于软键盘是否还开着** —— 间歇发作。
    #   box_text() 用「text == hint」能挡掉已知情况，但挡不住
    #   「hint 属性本身没进 dump」的变体。
    #
    #   而「目标文本出现在 input_top 上方」是**正面证据**：
    #   只有真的进到消息区才会命中。它比「框是不是空的」可靠得多。
    #
    # 输入框只用来排除一种情况：框里**还留着这段话**（没点中发送）。
    # 这时即使屏幕上碰巧也有一条一样的（比如上次发的同一条），也不算成功。
    box_holds_msg = bool(box_now) and box_now == clean(msg)
    ok = bool(in_msg) and not box_holds_msg

    # ---- 检测点 2：点发送之后 ----
    # 对比两次快照，找出「发送前有、发送后没了」的 —— 那些被我的消息顶出去了。
    after_send = _snapshot_msgs(xml)
    missing = _diff_msgs(before_send, after_send, exclude=msg)
    log('  [检测2] 发送后有 %d 条，被顶出 %d 条'
        % (len(after_send), len(missing)))
    for t in missing:
        log('    ⚠ 被顶出: %r' % t[:40])

    log('')
    log('%s 总耗时 %.0f ms' % ('✅ 已发送' if ok else '❌ 未确认',
                               (time.perf_counter() - t_all) * 1000))

    # 只有发送成功才回家：失败时留在原地，方便下一步诊断。
    if ok and go_home:
        _go_home_after(log)

    if return_info:
        return {
            'sent': ok,
            'missing': missing,
            'before_count': len(before_send),
            'after_count': len(after_send),
            'gap': bool(missing),
        }
    return ok


def _snapshot_msgs(xml):
    """当前会话可视区的消息文本，按 y 从上到下。"""
    out = []
    for n in nodes(xml):
        if n['rid'].endswith('/bkl') and n['text'].strip():
            out.append({'text': n['text'], 'y': n['bounds'][1]})
    out.sort(key=lambda m: m['y'])
    return out


def _diff_msgs(before, after, exclude=None):
    """before 里有、after 里没有的（= 被顶出可视区的）。

    排除自己刚发的那条（它本来就不在 before 里，但保险起见）。

    注意用「多重集」计数，不是 set —— 重复文本很常见
    （连着两个"嗯"），用 set 会把第二个当成"没有"。
    """
    from collections import Counter

    after_counter = Counter(m['text'] for m in after)
    out = []
    for m in before:
        t = m['text']
        if exclude and t == exclude:
            continue
        if after_counter[t] > 0:
            after_counter[t] -= 1
            continue
        out.append(t)
    return out


def _go_home_after(log):
    """发送后的回家动作。

    单独抽出来是为了让「回家失败」只影响日志，不影响 send 的返回值：
    消息已经发出去了，回家是附加动作。

    为什么不直接调 goto_list：
        发送后键盘开着，goto_list 会先按一次返回「收键盘」。
        但如果此时已经在列表（比如 dry run 之后被外部切走了），
        那次返回就把微信退到后台了。
        所以这里每一步都重新判定页面，不假设起点是聊天页。
    """
    log('')
    log('=== 5. 回家 ===')
    t0 = time.perf_counter()

    xml = dump()
    k = classify(xml)

    # 已经在列表，什么都不做
    if k == 'wechat_list':
        ms = (time.perf_counter() - t0) * 1000
        log('  ✓ 已在列表（%.0f ms）' % ms)
        tick('home', t0)
        return True

    # 不在微信，拉起来
    if k == 'not_wechat':
        su('am start -n com.tencent.mm/.ui.LauncherUI')
        xml, _ = wait_for(lambda x: classify(x) in ('wechat_list', 'wechat_chat'),
                          timeout=3.0, wait_first=1.5)
        k = classify(xml)
        if k == 'wechat_list':
            ms = (time.perf_counter() - t0) * 1000
            log('  ✓ 已回列表（重开微信，%.0f ms）' % ms)
            tick('home', t0)
            return True
        if k != 'wechat_chat':
            log('  ⚠ 不在聊天页也不在列表（%s）' % k)
            return False

    # 在聊天页：键盘开着时第一次返回只收键盘，所以最多按两次，
    # 每次按完都重新判定，不预设「第一次一定无效」。
    #
    # 实测（_probe_home4.py + 压测）：
    #   按键本身     120-144ms
    #   界面切换      约 200ms 内完成
    #   全量 dump     400-600ms（主要成本）
    #
    # 关键：这里用「单次 dump」而不是 wait_for 轮询。
    # 轮询在没命中时会立刻再 dump 一次，白花 400ms；
    # 而界面切换 200ms 就完成了，等 200ms 后 dump 一次就能拿到正确结果。
    for i in range(2):
        su('input keyevent 4')
        time.sleep(0.20)

        xml = dump()
        k = classify(xml)

        if k == 'wechat_list':
            ms = (time.perf_counter() - t0) * 1000
            log('  ✓ 已回列表（按 %d 次，%.0f ms）' % (i + 1, ms))
            tick('home', t0)
            rows = parse_list(xml)
            for r in rows[:3]:
                log('    %-14r %r' % (r['name'], (r['preview'] or '')[:30]))
            return True

        # 退过头了
        if k == 'not_wechat':
            su('am start -n com.tencent.mm/.ui.LauncherUI')
            xml, _ = wait_for(lambda x: classify(x) == 'wechat_list',
                              timeout=3.0, wait_first=1.5)
            if classify(xml) == 'wechat_list':
                ms = (time.perf_counter() - t0) * 1000
                log('  ✓ 已回列表（重开微信，%.0f ms）' % ms)
                tick('home', t0)
                return True
            break

    ms = (time.perf_counter() - t0) * 1000
    log('  ⚠ 没回到列表（当前 %s，%.0f ms）' % (classify(xml), ms))
    return False


if __name__ == '__main__':
    # 参数必填。
    # 原来有默认值 '目标会话' / '测试v12' —— 少传参数不会报错，
    # 而是真的往一个叫「目标会话」的会话发「测试v12」。
    # 这不是设计，是运气：用户一旦真有个叫「目标会话」的会话就发出去了。
    if len(sys.argv) < 3:
        print()
        print('用法: python scripts/send_v12.py <会话名> "<内容>" [--dry]')
        print()
        print('  <会话名>  要和微信列表里完全一致（含空格和表情）')
        print('  --dry     走完流程但不点发送，第一次接通时先用这个')
        print()
        print('  先跑 python scripts/chain.py locate 看当前有哪些会话。')
        sys.exit(1)

    target = sys.argv[1]
    msg = sys.argv[2]
    dry = '--dry' in sys.argv
    r = send(target, msg, dry=dry, return_info=True)
    ok = bool(r.get('sent'))
    print()
    for k, v in T.items():
        print('  %-6s %6.0f ms (n=%d)' % (k, sum(v) / len(v), len(v)))

    # ---- 机器可读的结论 ----
    #
    # 为什么需要这个：
    #   退出码只有 0/1，而 1 既可能是「参数错」也可能是「环境问题」。
    #   AGENTS.md 建议 AI「看输出文本判断」，但中文提示改一个字判断就失效。
    #   所以最后打一行稳定的 key=value，AI 解析这个就行，不用 match 中文。
    #
    # 格式固定为：
    #   RESULT=OK
    #   RESULT=DRY            走完了流程但**没点发送**（第六轮 BUG-02 新增）
    #   RESULT=FAIL reason=<稳定的英文标记> missing=<n>
    #
    # ★ 为什么 DRY 必须单独一个值（第六轮 BUG-02）★
    #
    # 第六轮实测：--dry 和真发的输出**逐字节同构**，都是 RESULT=OK。
    # 而 AGENTS.md 明说「解析 RESULT= 比解析中文提示稳」，于是：
    #   · AI 跑 dry 验证流程 → 看到 OK → 以为消息真发出去了
    #   · 或者把它当成「已经通知过对方」
    # 两种误判都会发生，而且没人能从输出上看出来。
    #
    # 为什么不写成 RESULT=OK dry=1：
    #   附加字段很容易在被 `RESULT.startswith('OK')` 之类的解析里
    #   归成「成功」—— 而 dry 的本质是「**没有发**」。
    #   让它是独立的值，解析器必须显式处理，漏掉就会走到「不是 OK」那一支，
    #   最坏的结果是「没确认」，而不是「假成功」。
    #
    # reason 的取值（这就是契约，改这里要同步 AGENTS.md）：
    #   no_such_chat        会话名不存在（多半是名字没换成真的）
    #   cannot_reach_list   回不到会话列表
    #   cannot_click        点不到会话行
    #   cannot_enter        进不去聊天页
    #   no_input_box        聊天页里找不到输入框
    #   input_failed        文字没输进去
    #   bad_chars           文本含会被微信转义的半角字符
    #   not_verified        走了流程但没确认发出（最危险，可能是假成功）
    #   empty_content       内容为空（第六轮 BUG-01）
    print()

    if r.get('dry'):
        # dry 走完了流程（回列表 → 进会话 → 输入 → 校验），只是**没点发送**。
        # 所以它证明的是「流程通」，不是「消息到了」。
        print('RESULT=DRY')
        print('# 走完了流程但没点发送 —— 消息**没有**发出去。')
        print('# 这一步验证的是「环境能跑通」，不是「对方收到了」。')
        print('# 要真发：去掉 --dry 重跑一次')
        sys.exit(0)

    if ok:
        print(f'RESULT=OK missing={len(r.get("missing") or [])}')
        missing = r.get('missing') or []
        if missing:
            # missing 不是失败，是「发送期间被顶出去的消息」
            print('MISSING=' + ' | '.join(missing))

            # ---- 主动给出下一步（F-2）----
            #
            # 为什么要在代码里说，而不是只写在文档里：
            #   用户只会说「帮我安装这个项目」，AI 就自己开工了。
            #   它不会去读 docs/ 才知道「missing 非空该补」。
            #   所以该做的事必须在这一行输出里直接告诉它。
            #
            # 注意：仍然不自动补 —— 补不补取决于那几条重不重要，
            # 只有调用方知道。这里只说「可以补」，不说「我已经补了」。
            #
            # ★ --forward 不能省（第四轮测试的教训，见假设 30）★
            #   missing 一定比状态尾部**新**，所以要正向追加。
            #   不加这个参数，catchup 会走「补更旧的历史」那条分支，
            #   把这几条最新消息插到状态最前面 —— 尾部还是旧消息，
            #   下一次 listen 必然 gap=real，脏状态自我繁殖。
            print(f'NEXT=catchup {target} --forward '
                  f'--stop-at "{missing[0]}"')
            print('# 上面这行可以补回被顶出去的消息。'
                  '不补也不影响继续用，只是那几条你没看到。')
            print('# --forward 必须带着：missing 比状态尾部新，'
                  '去掉它会把最新消息插到状态最前面。')
        else:
            print('NEXT=none')
    else:
        err = r.get('error') or ''

        # 把中文错误映射成稳定标记
        REASONS = [
            ('会话不存在', 'no_such_chat'),
            ('到不了列表', 'cannot_reach_list'),
            ('点不到会话', 'cannot_click'),
            ('进不去会话', 'cannot_enter'),
            ('没有输入框', 'no_input_box'),
            ('输入被改写', 'bad_chars'),      # 第六轮 BUG-04：转义 ≠ 输入法问题
            ('输入失败', 'input_failed'),
            ('特殊字符', 'bad_chars'),
            ('空内容', 'empty_content'),      # 第六轮 BUG-01
        ]
        reason = 'not_verified'
        for zh, en in REASONS:
            if zh in err:
                reason = en
                break

        print(f'RESULT=FAIL reason={reason}')
        print(f'REASON_TEXT={err}')

        # ★ not_verified 单独给退出码 2（第四轮测试的建议）★
        #
        # 原来所有失败都是 1，于是「真没发出去」和「发出去了没确认」
        # 只能靠 reason 区分 —— 而调用方最容易犯的错就是看到非 0
        # 直接重发，于是消息复制了一条（第三轮就是这么坏掉的）。
        #
        # 2 的语义是：**不确定**。正确动作是回会话看一眼，
        # 不是重发。这和「1 = 确定失败，可以重发」区分开了。
        if reason == 'not_verified':
            print('# reason=not_verified 表示「不确定」，不是「确定失败」。')
            print('# 先回会话看最后一条是不是你的：')
            print(f'#     python scripts/listen.py read {target}')
            print('# 是你的 → 已发出，不要重发（重发就是同一条发两遍）')
            print('# 不是你的 → 真没发出去，可以重发')
            sys.exit(2)

    # 退出码：0 成功 / 1 确定失败 / 2 不确定（not_verified）。
    sys.exit(0 if ok else 1)
