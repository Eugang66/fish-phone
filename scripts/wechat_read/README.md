# scripts/wechat_read · Frida 读完整历史

> 这条路**能跑通**，但代价大：必须重启微信，约 90 秒 + 对话中断。
>
> **日常聊天不要用它** —— 用 `scripts/listen.py`。
> 只在「需要看很久以前的完整历史」时才上这里。

---

## 为什么要重启微信

```
微信主进程对 frida 的 enumerate_processes 隐形（反调试）
→ attach 不上去
→ 只能 spawn（新起一个进程）
→ 也就是必须重启微信
```

**这是微信的反调试机制，不是我们做不到。** 实测确认。

---

## 管线

四步，每个脚本吃上一个的输出：

```
hook_final.py           hook sqlite3_column_text，抓微信自己的查询结果
      ↓  产出 chat_final.json
extract_timeline.py     从 UI 树抓时间戳（数据库里拿不到可靠的时间）
      ↓  产出 ui_timeline.json
fuse.py                 按时间戳合并 + wxid → 昵称映射
      ↓  产出 android_fused.json
clean_final.py          清洗成可读文本
      ↓  产出 聊天记录.txt
```

**为什么时间要从 UI 树拿**：
hook 到的时间戳列索引是错乱的（实测内容出现在第 8 列而不是第 4 列），
`column_int64` 拿不到可靠值。UI 树的 `br1` 节点反而准确。

---

## 各文件

| 文件 | 作用 | 能直接跑吗 |
|---|---|---|
| `hook_final.py` | 主注入脚本，hook 微信的 SQLite 查询 | ✅ 有 `__main__` |
| `extract_timeline.py` | 从 UI 树提取时间锚点 | ✅ 有 `__main__` |
| `fuse.py` | 合并两个来源 + 昵称映射 | ✅ 有 `__main__` |
| `clean_final.py` | 清洗导出 | ❌ **没有 `__main__`，被 fuse 之后手工调** |
| `extract_production.py` | hook 的另一种实现（更完整但更慢） | ✅ 有 `__main__` |
| `safe_ops.py` | 页面门控的点击/滑动，防误触 | 库，被其他脚本 import |

**`clean_final.py` 是已知缺陷**：文档把它列在管线里，但它没有入口，
只能手工调函数。这是 P1-4 记录的问题，尚未修。

---

## 依赖

```powershell
python -m pip install frida pycryptodome
```

`pycryptodome` 只在 `extract_production.py` 里用到（AES 解密）。

---

## 已知限制

| 限制 | 说明 |
|---|---|
| 必须重启微信 | 90 秒，对话中断 |
| frida 两端版本要一致 | 手机端 frida-server 和本机 frida 版本 |
| hook 要在 resume 之前注入 | 晚了就抓不到初始化查询 |
| 字符串要读 length | `column_text` 返回指针不是 `\0` 结尾串，必须配 `column_bytes` |

---

## 完整指南

[`inner/案例/FRIDA_MOBILE_GUIDE.md`](../../inner/案例/FRIDA_MOBILE_GUIDE.md)

那里面有注入时序、三轮失败的教训、以及每一步的判断依据。
