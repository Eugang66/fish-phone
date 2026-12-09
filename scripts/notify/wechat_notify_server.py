#!/usr/bin/env python3
"""微信通知接收服务。

手机上的转发 App（SmsForwarder 之类）把微信通知 POST 到这里，
按会话存成 JSONL，等读取方自己来取。

为什么是独立脚本而不是 DSH 插件：
  our-free-model 每次更新都会重写 profile 的 bundles 列表，把别的插件删掉。
  一个自己挂着端口的脚本不受这个影响。

用法：
  python wechat_notify_server.py
  然后浏览器打开 http://127.0.0.1:18790/ 看状态。

手机端填什么地址：
  启动时会打印出来（自动检测本机 LAN IP），不要照抄文档里的例子。

默认只绑 127.0.0.1（本机）。
  手机要推送就必须绑 LAN，设环境变量：
      $env:WECHAT_NOTIFY_BIND = '0.0.0.0'
  注意：这个服务没有鉴权，绑 0.0.0.0 等于同 WiFi 下谁都能读你的消息。
  只在可信网络里这么做。
"""

from __future__ import annotations

import json
import os
import re
import socket
import sys
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

# Windows 默认控制台是 GBK，print('⚠ ...') 会直接崩：
#   UnicodeEncodeError: 'gbk' codec can't encode character '\u26a0'
# 而且崩在启动阶段，看起来像「服务起不来」。
# 其他 scripts/*.py 都有这一行，唯独这个文件漏了。
sys.stdout.reconfigure(encoding='utf-8')

# SmsForwarder 的 [msg] 是多行载荷，解析逻辑单独放一个文件
sys.path.insert(0, str(Path(__file__).parent))
from sf_payload import (  # noqa: E402
    is_smsforwarder_payload,
    parse_smsforwarder_payload,
    split_wechat_text,
)

# ---------------------------------------------------------------------------
# 配置
# ---------------------------------------------------------------------------

PORT = int(os.environ.get('WECHAT_NOTIFY_PORT', '18790'))
# 默认只绑本机。手机要推送必须显式设 WECHAT_NOTIFY_BIND。
# 为什么默认保守：这个服务没有鉴权，绑 0.0.0.0 等于同 WiFi 下谁都能读你的微信消息。
BIND = os.environ.get('WECHAT_NOTIFY_BIND', '127.0.0.1')

# 存储目录：默认放在**仓库内**的 data/ 下。
#
# 为什么不用 ~/.fish-phone/（早期版本用的是这个）：
#   实测踩过 —— 在 DSH 等沙箱环境里，家目录不可写，
#   append() 抛 PermissionError，而异常没被 catch，
#   结果手机端收到「unexpected end of stream」，看起来像网络问题。
#
# 为什么不用 ~/.dsh/：
#   那是 DSH 的配置目录，把真实聊天记录混进去会污染 profile，
#   删 profile 时容易误删。
#
# 仓库内最省事：装在哪就写在哪，卸载就是删目录，沙箱也一定可写。
_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
STORE = Path(os.environ.get('WECHAT_NOTIFY_DIR')
             or _REPO_ROOT / 'data' / 'wechat-notify')
MAX_PER_CHAT = int(os.environ.get('WECHAT_NOTIFY_MAX', '1000'))


class StoreError(Exception):
    """存储层失败（目录不可写、磁盘满等）。

    单独定义一个异常类型，是为了让 HTTP 层能区分：
        解析错 → 400（对方发的东西不对）
        存储错 → 500 + 明确原因（本机环境问题）

    不能让它像以前那样直接断流 —— 那会让「目录不可写」看起来像「网络不通」。
    """

# 命中这些词的消息会标 important
IMPORTANT_KEYWORDS: list[str] = []
# 这些会话的所有消息都标 important
IMPORTANT_CHATS: list[str] = []


# ---------------------------------------------------------------------------
# 解析
# ---------------------------------------------------------------------------
#
# 拆「[N条]发送者: 内容」的逻辑在 sf_payload.py，这里只留分类。


def classify(record: dict) -> bool:
    if record['chat'] in IMPORTANT_CHATS:
        return True
    if not IMPORTANT_KEYWORDS:
        return False
    hay = f"{record.get('rawText', '')} {record.get('body', '')}"
    return any(k and k in hay for k in IMPORTANT_KEYWORDS)


def to_record(payload: dict) -> dict | None:
    """把一条来件转成记录；没有会话名就返回 None（存不进也找不回）。

    两种来件形态：
      1. 结构化：{"chat": '目标会话', "text": "..."} —— 自己或别的转发工具发的
      2. SmsForwarder：{"chat": "<多行载荷>"} —— 模板是 {"chat":"[msg]"}
         载荷里同时含包名、正文、会话名，需要拆
    """
    if not isinstance(payload, dict):
        return None

    raw_chat = str(payload.get('chat') or payload.get('title') or '')
    raw_text = str(payload.get('text') or payload.get('body')
                   or payload.get('content') or '')

    # SmsForwarder 把整个载荷塞进 chat 字段，正文为空
    if is_smsforwarder_payload(raw_chat):
        parsed = parse_smsforwarder_payload(raw_chat)
        chat = parsed.get('chat') or ''
        text = parsed.get('text') or ''
    else:
        chat = raw_chat.strip()
        text = raw_text

    if not chat:
        return None

    batched, sender, body = split_wechat_text(text)

    try:
        t = float(payload.get('time') or payload.get('timestamp') or 0)
    except (TypeError, ValueError):
        t = 0
    # 毫秒还是秒，按数量级判断
    if t <= 0:
        t = time.time() * 1000
    elif t < 1e11:
        t = t * 1000

    rec = {
        'chat': chat,
        'rawText': text,
        'sender': sender,
        'body': body,
        'batched': batched,
        'number': int(payload.get('number') or batched) or batched,
        'time': int(t),
        'receivedAt': int(time.time() * 1000),
        'source': str(payload.get('source') or 'smsforwarder'),
    }

    # ★ 自检请求自动降级（第八轮）★
    #
    # 第八轮实测：为了确认服务活着，跑了一次
    #   Invoke-WebRequest POST / '{"chat":"链路自检","text":"probe"}'
    # → 监听立刻 WAKE 退出，自检被当成了新消息。
    #
    # 根子上的问题是：**「我想确认它好不好」不该产生副作用。**
    # 但要求每个自检脚本都记得加 "source":"probe" 是不现实的 ——
    # 紧急时人只会敲最短的那条命令。
    #
    # 所以这里做一层兜底识别，但**判据必须窄**：
    #
    #   ✅ 「链路自检」「自检」「探测」「probe」，且**整段就是这个词**
    #   ❌ 只要正文里出现 'probe' 就标记 —— 真人说「我在 probe 这个问题」
    #      会被误伤成自检，那条消息就永远不叫醒人了。
    #
    #     「漏叫醒一条真人消息」比「多叫醒一次自检」严重得多：
    #      前者是静默丢消息（本项目最怕的），后者只是多睁一次眼。
    #
    # 所以只认两种强信号：
    #   ① 会话名本身像自检（链路自检 / 自检 / probe / test）
    #   ② 正文去掉前缀和空白后，**等于**某个自检词
    #
    # 注意：**只降级叫醒，不丢弃数据** —— 记录照常归档，
    # 事后仍然能查到「当时确实发过一次自检」。
    if rec['source'] == 'smsforwarder':
        CHAT_HINTS = ('自检', '探测', 'probe', '链路检查')
        BODY_EXACT = {'probe', 'test', '自检', '探测', '测试'}
        chat_l = (rec['chat'] or '').lower()
        # 正文可能是 "联系人B: xxx" 这种带前缀的形式，取冒号后面那段比
        body_l = (rec['body'] or '').split(':')[-1].strip().lower()
        if (any(w in chat_l for w in CHAT_HINTS)
                or body_l in BODY_EXACT):
            rec['source'] = 'probe-auto'

    rec['important'] = classify(rec)
    return rec


# ---------------------------------------------------------------------------
# 存储
# ---------------------------------------------------------------------------

class Store:
    """每个会话一个 JSONL 文件，外加一个索引。

    逐行追加比整文件重写便宜；索引让「列出会话」不必扫所有文件。
    """

    def __init__(self, root: Path, max_per_chat: int):
        self.root = root
        self.max = max_per_chat
        self.index_path = root / 'index.json'
        self.index: dict = {'chats': {}}
        self.lock = threading.Lock()

    def init(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        try:
            self.index = json.loads(self.index_path.read_text('utf-8'))
        except (OSError, json.JSONDecodeError):
            self.index = {'chats': {}}

    def file_for(self, chat: str) -> Path:
        # 会话名是任意中文，编成十六进制避免路径问题
        safe = chat.encode('utf-8').hex()[:120]
        return self.root / f'{safe}.jsonl'

    def append(self, rec: dict) -> None:
        """追加一条记录。

        写失败时必须把原因抛清楚，不能让它变成「手机端断流」。

        实测踩过的坑：
            存储目录不可写（PermissionError）时，异常从 Handler 里逃出去，
            HTTP 连接直接断掉，手机端 SmsForwarder 的 Logs 里只看到
            「unexpected end of stream on Connection{127.0.0.1:18790}」。
            看起来像网络问题，实际是服务端崩了，排查方向完全错。
        """
        with self.lock:
            try:
                line = json.dumps(rec, ensure_ascii=False) + '\n'
                with self.file_for(rec['chat']).open('a', encoding='utf-8') as f:
                    f.write(line)

                entry = self.index['chats'].setdefault(rec['chat'], {'count': 0})
                entry['count'] += 1
                entry['lastAt'] = rec['time']
                entry['lastText'] = rec['rawText']
                entry['lastBody'] = rec['body']
                entry['lastSender'] = rec['sender']
                if rec['important']:
                    entry['important'] = entry.get('important', 0) + 1

                self.index_path.write_text(
                    json.dumps(self.index, ensure_ascii=False, indent=2),
                    encoding='utf-8')
            except OSError as exc:
                raise StoreError(
                    f'写存储失败（目录 {self.root}）：{exc}. '
                    f'检查目录是否可写，或用环境变量 WECHAT_NOTIFY_DIR '
                    f'指向一个可写目录。') from exc

    def trim(self, chat: str) -> None:
        recs = self.read(chat, 10 ** 9)
        if len(recs) <= self.max:
            return
        kept = recs[-self.max:]
        body = '\n'.join(json.dumps(r, ensure_ascii=False) for r in kept) + '\n'
        self.file_for(chat).write_text(body, encoding='utf-8')
        with self.lock:
            e = self.index['chats'].get(chat)
            if e:
                e['count'] = len(kept)
                self.index_path.write_text(
                    json.dumps(self.index, ensure_ascii=False, indent=2),
                    encoding='utf-8')

    def read(self, chat: str, limit: int) -> list[dict]:
        p = self.file_for(chat)
        if not p.exists():
            return []
        out = []
        for line in p.read_text('utf-8').splitlines():
            if not line.strip():
                continue
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                # 半截行（写入时崩溃）跳过，不影响其余
                continue
        return out[-limit:]

    def chats(self) -> list[dict]:
        items = [{'chat': k, **v} for k, v in self.index.get('chats', {}).items()]
        items.sort(key=lambda x: x.get('lastAt') or 0, reverse=True)
        return items


STORE_OBJ = Store(STORE, MAX_PER_CHAT)


# ---------------------------------------------------------------------------
# HTTP
# ---------------------------------------------------------------------------

def fmt_time(ms: int) -> str:
    try:
        return datetime.fromtimestamp(ms / 1000).strftime('%m-%d %H:%M:%S')
    except (ValueError, OSError):
        return '?'


class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def log_message(self, fmt: str, *args) -> None:
        # 默认日志太吵，只保留一行摘要
        print(f'  {self.address_string()} {fmt % args}', flush=True)

    # -- helpers ----------------------------------------------------------

    def _send(self, status: int, body: dict) -> None:
        payload = json.dumps(body, ensure_ascii=False).encode('utf-8')
        self.send_response(status)
        self.send_header('content-type', 'application/json; charset=utf-8')
        self.send_header('content-length', str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def _body(self) -> dict | list | None:
        try:
            n = int(self.headers.get('content-length') or 0)
        except ValueError:
            return None
        if n <= 0:
            return None
        raw = self.rfile.read(n)
        try:
            return json.loads(raw.decode('utf-8'))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return None

    # -- routes -----------------------------------------------------------

    def do_POST(self) -> None:
        payload = self._body()
        if payload is None:
            return self._send(400, {'ok': False,
                                    'error': 'body 不是合法 JSON'})

        # 接受单条或批量
        items = payload if isinstance(payload, list) else [payload]
        accepted = []
        for item in items:
            rec = to_record(item)
            if not rec:
                continue
            try:
                STORE_OBJ.append(rec)
                STORE_OBJ.trim(rec['chat'])
            except StoreError as exc:
                # 存储挂了要明确告诉对方「是本机写不进去」，
                # 不能让它断流变成「网络问题」。
                print(f'  ❌ 存储失败：{exc}', flush=True)
                return self._send(500, {
                    'ok': False,
                    'error': 'store_error',
                    'detail': str(exc),
                    'hint': '设 WECHAT_NOTIFY_DIR 指向可写目录后重启服务',
                })
            accepted.append({'chat': rec['chat'], 'time': rec['time']})
            print(f"  + [{rec['chat']}] {rec['sender'] or '(无前缀)'}: "
                  f"{rec['body'][:40]}", flush=True)

        if not accepted:
            return self._send(400, {'ok': False,
                                    'error': '缺少 chat 字段，无法归档'})
        return self._send(200, {'ok': True, 'accepted': accepted})

    def do_GET(self) -> None:
        from urllib.parse import urlparse, parse_qs

        u = urlparse(self.path)
        q = parse_qs(u.query)

        # 三个路径分开，避免一个分支吃掉所有请求：
        #   /status      自检
        #   /read        读会话（列表或详情，看 chat 参数）
        #   /            同上，方便手机或浏览器直接打开
        if u.path == '/status':
            chats = STORE_OBJ.chats()
            total = sum(c.get('count', 0) for c in chats)
            return self._send(200, {
                'ok': True,
                'port': PORT,
                'storage': str(STORE),
                'chats': len(chats),
                'records': total,
                'listening': True,
            })

        if u.path not in ('/', '/read'):
            return self._send(404, {'ok': False, 'error': 'not found'})

        chat = (q.get('chat') or [None])[0]
        try:
            limit = int((q.get('limit') or ['30'])[0] or 30)
        except ValueError:
            limit = 30
        only_imp = (q.get('important') or ['0'])[0] == '1'

        if not chat:
            chats = STORE_OBJ.chats()
            if not chats:
                return self._send(200, {
                    'ok': True, 'count': 0,
                    'text': ('还没有收到任何通知。\n'
                             '检查手机能否访问本机，以及转发地址是否正确。'),
                })
            lines = []
            for c in chats:
                who = c.get('lastSender') or '（无前缀）'
                prev = (c.get('lastBody') or c.get('lastText') or '')[:60]
                lines.append(f"{c['chat']}  ({c.get('count', 0)} 条)  "
                             f"last: {who}: {prev}")
            return self._send(200, {'ok': True, 'count': len(chats),
                                    'text': '\n'.join(lines)})

        recs = STORE_OBJ.read(chat, min(max(limit, 1), 1000))
        if only_imp:
            recs = [r for r in recs if r.get('important')]
        if not recs:
            return self._send(200, {
                'ok': True, 'count': 0,
                'text': f'没有 {chat} 的记录。不带 chat 参数可列出所有会话。',
            })

        lines = []
        for r in recs:
            who = r.get('sender') or '（无发送者前缀）'
            flag = ' [!]' if r.get('important') else ''
            batch = ''
            if (r.get('batched') or 1) > 1:
                batch = f" (+{r['batched'] - 1} 条未展开)"
            lines.append(f"[{fmt_time(r['time'])}] {who}: "
                         f"{r.get('body', '')}{batch}{flag}")

        return self._send(200, {
            'ok': True,
            'count': len(recs),
            'chat': chat,
            'text': f'# {chat}（最新 {len(recs)} 条）\n\n' + '\n'.join(lines),
        })

    def do_HEAD(self) -> None:
        self._send(200, {'ok': True})


def local_ips() -> list[str]:
    """本机非回环 IPv4，用来在启动时提示手机该填什么。"""
    out = []
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if not ip.startswith('127.') and ip not in out:
                out.append(ip)
    except OSError:
        pass
    return out


def main() -> int:
    STORE_OBJ.init()

    try:
        srv = ThreadingHTTPServer((BIND, PORT), Handler)
    except OSError as exc:
        print(f'❌ 端口 {PORT} 绑定失败：{exc}')
        print('   可能被占用。设环境变量 WECHAT_NOTIFY_PORT 换一个。')
        return 1

    print('=' * 56)
    print('微信通知接收服务')
    print('=' * 56)
    print(f'  监听    : {BIND}:{PORT}')
    print(f'  存储    : {STORE}')
    print(f'  每会话上限: {MAX_PER_CHAT} 条')
    print()

    if BIND in ('127.0.0.1', 'localhost'):
        # 默认值。手机连不上，要明说怎么改，别让人以为坏了。
        print('  ⚠ 只绑了本机，手机推不过来。')
        print()
        print('  要让手机推，先设绑定地址再启动：')
        print("    $env:WECHAT_NOTIFY_BIND = '0.0.0.0'")
        print()
        print('  然后手机端填（用本机的 LAN IP）：')
        for ip in local_ips() or ['<本机IP，用 ipconfig 看>']:
            print(f'    http://{ip}:{PORT}/')
        print()
        print('  注意：这个服务没有鉴权，绑 0.0.0.0 等于同 WiFi 下谁都能读。')
    elif BIND == '0.0.0.0':
        print('  手机转发填：')
        for ip in local_ips() or ['<本机IP，用 ipconfig 看>']:
            print(f'    http://{ip}:{PORT}/')
        print()
        print('  ⚠ 无鉴权，仅限可信网络。')
    else:
        print('  手机转发填：')
        print(f'    http://{BIND}:{PORT}/')

    print()
    print('  本机自检：')
    print(f'    http://127.0.0.1:{PORT}/status')
    print()
    print('  Ctrl+C 停止')
    print('=' * 56)
    print()

    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print('\n停止中...')
        srv.shutdown()
    return 0


if __name__ == '__main__':
    sys.exit(main())
