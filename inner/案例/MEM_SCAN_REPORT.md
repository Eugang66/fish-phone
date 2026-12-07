# 纯手机端方案验证报告

> 2026-12-01 · `/proc/<pid>/mem` 路线实测
> 结论：**部分可行，但比预期难**

---

## 一、验证了什么

### ✅ 前提条件满足

| 条件 | 状态 | 证据 |
|---|---|---|
| 设备 root | ✅ | `su` 可用 |
| 微信运行中 | ✅ | PID 26141，内存 684MB |
| 数据库已打开 | ✅ | `/proc/26141/fd` 里有 `EnMicroMsg.db`（fd 152/153） |
| `/proc/<pid>/mem` 可读 | ✅ | 权限 600，root 可读 |
| 能读已映射地址 | ✅ | 读 0x12c00000 拿到数据 |

### ✅ 内存里确实有微信数据

扫描 140 个可读区域（4096 MB），找到：

```
CREATE TABLE       418 处，3 个区域
sqlite_master       11 处，3 个区域
wxid_               44 处，3 个区域
chatroom           212 处，3 个区域
@chatroom           43 处，2 个区域
```

**找到的确定内容**：

```sql
-- message 表完整结构（EnMicroMsg.db 的）
CREATE TABLE IF NOT EXISTS message (
  msgId INTEGER PRIMARY KEY, msgSvrId INTEGER, type INT,
  status INT, isSend INT, isShowTimer INTEGER, createTime INTEGER,
  talker TEXT, content TEXT, imgPath TEXT, reserved TEXT,
  lvbuffer BLOB, transContent TEXT, transBrandWording TEXT,
  talkerId INTEGER, bizClientMsgId TEXT, bizChatId INTEGER,
  bizChatUserId TEXT, msgSeq INTEGER, flag INT,
  solitaireFoldInfo BLOB, historyId TEXT
)
```

```
群 ID: 54311842297@chatroom   （28 处）
成员: wxid_EXAMPLE_SELF, wxid_EXAMPLE_MEMBER_B,
      wxid_EXAMPLE_MEMBER_A, wxid_EXAMPLE_MEMBER_C
```

### ❌ 但拿不到聊天正文

dump 了 dalvik 主堆前 256 MB，提取出：

```
中文文本片段: 10405 个
```

**内容全是微信的 UI 文案和功能提示**：

```
'绘本儿歌' '绘画手工' '教育' '动画卡通'
'发表视频需要先创建视频号'
'微信推出青少年模式'
'视频号暂未向你的区域开放'
'成员戊'          ← 这是昵称，但只是 UI 显示
```

**没有一条聊天消息**：

```
❌ '成员己'（群里的发言）
❌ '<示例消息A>'（群里说过）
❌ '<示例消息B>'
❌ '联系人A'
❌ '群聊A'（群名）
```

---

## 二、为什么失败

### 原因 1：dump 的区域不对

24 MB 的 UI 文案确实在 dalvik 堆里，但**消息对象不在那里**。

微信的消息可能：
- 在 native 层的内存（`libwcdb.so` 的 C++ 堆）
- 已经从 Java 堆被 GC 掉了
- 在特定的 mmap 区域

**dalvik main space 是 Java 堆，微信的 DB 层是 native 实现，数据不在这里。**

### 原因 2：SQLite 明文页确实不存在

```
SQLite format 3  → 0 处
```

**这说明 WCDB 解密后的页不在进程内存的常规区域。**

可能：
- WCDB 用了自定义页格式（不是标准 SQLite 头）
- 或者数据直接映射给 native 层，不经过可读的匿名区域

### 原因 3：手机端 shell 工具不适合处理 UTF-8

实测：
```
strings        → 只提取 ASCII，中文全丢
tr + grep      → 中文变乱码
awk            → 没有 strtonum
```

**必须在电脑上做二进制分析**，但那就要 dump 传输。

---

## 三、必须说的代价

### dump 256 MB 的实测开销

```
设备端 dump      : 约 15 秒（4 × 64MB）
adb pull         : 6.6 秒（38.7 MB/s）
电脑端分析       : 约 10 秒
────────────────────────────
合计             : 约 32 秒，256 MB 流量
```

**这比 PC 端方案（1.8 秒）慢 18 倍，而且只拿到一堆 UI 文案。**

### 如果遍历全部 4 GB

```
4096 MB / 256 MB × 32 秒 ≈ 8.5 分钟
```

**而且还不保证找得到。**

---

## 四、纯手机端的可行路线（修正后）

### 路线 A：/proc/pid/mem（本报告验证的）❌

```
能力：能找到表结构、群 ID、成员 wxid
不能：拿到消息正文
原因：消息在 native 层，不在 Java 堆
```

**不建议继续，投入产出比太低。**

### 路线 B：Frida hook sqlite3_key

社区推荐（chainlesschain runbook）：

```javascript
const libwcdb = Module.findExportByName("libwcdb.so", "sqlite3_key");
Interceptor.attach(libwcdb, {
    onEnter(args) {
        // args[2] 就是密钥
        const key = args[2].readUtf8String();
        send({ type: 'key', value: key });
    }
});
```

**优点**：
- 直接拿到密钥
- 拿到后可以离线解密，不用反复 hook

**缺点**：
- 需要 Frida
- 微信 8.0+ 有反 Frida 检测
- 需要在登录瞬间 hook

**这个还没验证，是纯手机端最有希望的路线。**

### 路线 C：定期滚屏 + UI 树（已跑通的方式）

```
优点：不依赖 root 深入，不需要解密
缺点：慢，只能读屏幕可见的
```

**但这条路是确定可行的**，我们已经验证过 UI 树读取。

### 路线 D：微信自带备份 → 电脑解密（一次性）

```
我不打算电脑常开，但备份不需要常开
偶尔（每周）跑一次，补齐历史
```

**这个可以作为补充**，不冲突。

---

## 五、我的建议

**纯手机端，按这个优先级：**

```
1. Frida hook 拿密钥（最有希望，但要验证反检测）
   ↓ 如果失败
2. UI 树滚屏累积（确定可行，但慢）
   ↓ 补充
3. 定期备份到电脑解密（一次性，不需要常开）
```

**A 层（通知告知）用 SmsForwarder 29158★**，这个独立且成熟，可以先用起来。

---

## 六、这一步的收获

虽然没拿到消息，但确认了：

| 事实 | 价值 |
|---|---|
| `/proc/pid/mem` 可读 | ✅ 前提成立 |
| 微信 DB 已打开 | ✅ fd 152/153 |
| **消息不在 Java 堆** | ✅ 排除一个方向 |
| **SQLite 明文页不在常规内存区** | ✅ 排除一个方向 |
| 手机端 shell 不适合 UTF-8 | ✅ 工具约束 |
| dump 256MB 要 32 秒 | ✅ 成本量化 |

**排除两个错误方向，剩下的路更清楚了。**

---

## 七、代码位置

```
scripts/wechat_read/
├── probe_proc_mem.py       验证 /proc/pid/mem 权限 ✅
├── probe_proc_mem2.py      搜索 SQLite 头（方法有误）❌
├── scan_mem.py             逐区域扫描（awk 不支持）❌
├── scan_mem.sh             修正版扫描 ✅
├── scan_features.sh        多特征搜索 ✅
├── locate_regions.sh       定位热点区域 ✅
├── extract_strings.sh      提取 ASCII 字符串 ✅
├── extract_cn.sh           提取中文（乱码）❌
├── dump_mem.sh             dump 内存 ✅
└── analyze_dump.py         电脑端分析 ✅
```
