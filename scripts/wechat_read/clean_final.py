from pathlib import Path
"""清洗最终数据：去掉内部格式噪音。

噪音特征：
  '0:1:xxxx:wxid_xxx*#*'   - 表情/图片的 CDN 标识
  '<sysmsg ...'             - 系统消息
  '1783756023515:1:...'     - 内部时间序
  'https://registry...'     - GKD 订阅链接（被误抓）

保留：
  纯文本消息
  <img> / <emoji> / <appmsg>（标记类型）
"""

import json
import re
import sys
import time

sys.stdout.reconfigure(encoding='utf-8')

SRC = str(Path(__file__).parent) + r'\android_fused.json'



def main():
    # 输入不存在时给出该做什么，而不是抛 FileNotFoundError 堆栈。
    # 原始堆栈指向一个 .json 路径，新手根本看不出「要先去跑 hook」
    # ——这属于「报错必须指向该做的事」。（第四轮测试发现）
    if not Path(SRC).exists():
        print('❌ 没有找到 %s' % Path(SRC).name)
        print()
        print('   这个文件是 hook 的产物，要先跑一次 hook 才会生成：')
        print('     python scripts/wechat_read/hook_final.py <会话名>')
        print()
        print('   ★ hook 会重启微信，约 90 秒。')
        print('   ★ 也可以跳过清洗这一步 —— history.py 两个产物都能直接读。')
        return 1

    with open(SRC, encoding='utf-8') as f:
        d = json.load(f)

    msgs = d['messages']

    # 噪音模式
    NOISE = [
        re.compile(r'^\d+:\d+:[0-9a-f]+:wxid_'),          # CDN 标识
        re.compile(r'^\d{13}:\d+:'),                       # 内部时间序
        re.compile(r'^https?://'),                         # URL
        re.compile(r'^[0-9a-f]{32}$'),                     # 裸 md5
    ]

    # XML 消息类型识别
    def xml_type(s):
        if '<img' in s:
            return 'image'
        if '<emoji' in s:
            return 'emoji'
        if '<appmsg' in s:
            return 'appmsg'
        if '<sysmsg' in s:
            return 'system'
        if '<voip' in s:
            return 'voip'
        return 'xml'


    clean = []
    for m in msgs:
        c = m['content']

        # XML 消息
        if c.startswith('<'):
            t = xml_type(c)
            # 系统消息单独处理
            if t == 'system':
                # 尝试提取系统消息文本
                txt = re.sub(r'<[^>]+>', '', c)
                txt = re.sub(r'\s+', ' ', txt).strip()
                if txt and len(txt) < 200:
                    clean.append({
                        'order': len(clean),
                        'time_marker': m['time_marker'],
                        'sender_name': '系统',
                        'sender_wxid': m['sender_wxid'],
                        'type': 'system',
                        'content': txt,
                    })
                continue
            clean.append({
                'order': len(clean),
                'time_marker': m['time_marker'],
                'sender_name': m['sender_name'] or m['sender_wxid'],
                'sender_wxid': m['sender_wxid'],
                'type': t,
                'content': '[%s]' % {'image': '图片', 'emoji': '表情',
                                     'appmsg': '链接/文件'}.get(t, 'XML'),
            })
            continue

        # 噪音过滤
        if any(p.match(c) for p in NOISE):
            continue

        # 太短的无意义内容
        if len(c) <= 1 and c not in ('？', '?', '嗯', '好'):
            continue

        clean.append({
            'order': len(clean),
            'time_marker': m['time_marker'],
            'sender_name': m['sender_name'] or m['sender_wxid'],
            'sender_wxid': m['sender_wxid'],
            'type': 'text',
            'content': c,
        })

    print('=== 清洗结果 ===')
    print('  原始: %d' % len(msgs))
    print('  清洗后: %d' % len(clean))
    print()

    # 类型统计
    from collections import Counter
    types = Counter(c['type'] for c in clean)
    print('  类型分布: %r' % dict(types))
    print()

    print('=== 清洗后的消息 ===')
    for c in clean:
        print('  [%2d] %-16s %-10s %r'
              % (c['order'] + 1,
                 (c['time_marker'] or '-')[:16],
                 c['sender_name'][:10],
                 c['content'][:50]))

    out = {
        'target': d['target'],
        'fused_at': d['fused_at'],
        'count': len(clean),
        'wxid_to_name': d['wxid_to_name'],
        'messages': clean,
    }
    out_path = str(Path(__file__).parent) + r'\android_clean.json'
    with open(out_path, 'w', encoding='utf-8') as f:
        json.dump(out, f, ensure_ascii=False, indent=2)

    # 最终 TXT
    txt = str(Path(__file__).parent) + r'\聊天记录.txt'
    with open(txt, 'w', encoding='utf-8') as f:
        f.write('# 会话: %s\n' % d['target'])
        f.write('# 来源: Android 纯手机端（Frida hook + UI 树融合）\n')
        f.write('# 消息: %d 条\n' % len(clean))
        f.write('# 导出: %s\n' % time.strftime('%Y-%m-%d %H:%M:%S'))
        f.write('\n')
        f.write('# 昵称映射:\n')
        for w, n in d['wxid_to_name'].items():
            f.write('#   %s = %s\n' % (w, n))
        f.write('\n' + '=' * 50 + '\n\n')

        for c in clean:
            ts = ('[%s] ' % c['time_marker']) if c['time_marker'] else ''
            f.write('%s%s: %s\n' % (ts, c['sender_name'], c['content']))

    print()
    print('保存: %s' % out_path)
    print('TXT : %s' % txt)
    print()
    print('=== TXT 预览 ===')
    with open(txt, encoding='utf-8') as f:
        for i, line in enumerate(f):
            if i > 35:
                break
            print('  %s' % line.rstrip())


if __name__ == '__main__':
    sys.exit(main() or 0)
