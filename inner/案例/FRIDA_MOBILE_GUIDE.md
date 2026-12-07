# 纯手机端读取聊天记录 · 完整技术方案

> 2026-12-01 · 小米8（dipper / HyperOS / Android 13 / Magisk 30.7）
> 微信 8.0.80 · **不依赖电脑，全部在手机上完成**
> 本文档是给同类任务（QQ/钉钉/Telegram 等）复用的模板

---

## 一、先说结论

**纯手机端可行，路径是：Frida hook 微信的 SQLite 查询，直接抄它的查询结果。**

关键认知转变：

```
❌ 我最初想的：解密数据库（SQLCipher）→ 太难，微信一直在加强
✅ 实际可行：hook 微信自己的查询 → 它解密好、解析好，我抄结果
```

**绕开了所有加密细节。**

---

## 二、搜索社区的正确姿势（关键经验）

### 2.1 必须带上「已 root」这个前提去搜索

**错误的搜索**：

```
"微信聊天记录导出"
→ 出来全是 PC 端工具（WeChatMsg 42k★、WeFlow 16k★）
→ 全部需要电脑
```

**正确的搜索**：

```
"wechat android decrypt root"
"微信 android 数据库 解密 root"
"frida wechat sqlite3_key"
"android wechat hook 聊天记录"
```

### 2.2 搜索结果的价值排序

| 关键词 | 出来的东西 | 有用度 |
|---|---|---|
| `微信聊天记录导出` | PC 端工具 | ⭐ 完全不适用 |
| `wechat android decrypt` | 老旧脚本 | ⭐⭐ 部分参考 |
| **`frida wechat`** | **hook 方案** | **⭐⭐⭐⭐⭐ 核心** |
| **`/proc/pid/mem`** | **内存扫描** | ⭐⭐⭐ 部分可行 |
| `android accessibility wechat` | 无障碍方案 | ⭐⭐ 版本绑定 |

**最有价值的搜索关键词是 `frida`**，因为：
- Frida 是通用的动态分析框架
- 针对微信的 Frida 脚本有很多
- 不依赖具体版本（hook 的是函数名，不是 UI）

### 2.3 我找到的关键资源

| 资源 | 价值 |
|---|---|
| **chainlesschain/chainlesschain** | 完整的微信 DB 解密 runbook，含 frida hook 方案 |
| **TANGandXUE/wcdb-key-tool** | PC 端密钥提取（Windows runtime 扫描） |
| **hicccc77/WeFlow** | PC 端导出工具（16k★，有 HTTP API） |
| **DarkLineX/WechatBackupNoRoot** | 免 root 无障碍方案（只支持到微信 8.0.32） |

### 2.4 社区方案在微信 8.0.80 上的实际状态

```
❌ WechatBackupNoRoot（111★）     → 版本不支持（只到 8.0.32）
❌ MD5(IMEI+uin)[:7] 密钥派生     → 微信已弃用
❌ /proc/pid/mem 读 Java 堆        → 消息不在那里
⚠️ PC 端工具                      → 需要电脑
✅ Frida hook libWCDB.so          → 可用！
```

---

## 三、完整技术链路

```
① frida-server 运行在手机上
   /data/local/tmp/frida-server（本机已有，17.9.1）

② spawn 微信（绕过反调试）
   微信主进程在 frida 的 enumerate_processes 里不可见
   必须用 dev.spawn([pkg]) 启动，这样能 attach

③ 快速轮询等 libWCDB.so 加载  ← 关键！
   WCDB 在微信启动后期才加载
   必须在 spawn 暂停期就注入脚本，用 setImmediate 高频轮询
   
④ hook sqlite3_key → 抓密钥（可选，用于离线解密）
   或者跳过这步，直接做 ⑤

⑤ hook sqlite3_column_text / column_int64 → 抄查询结果
   这是最终采用的方法

⑥ 用 send_v12 的导航进入目标会话
   不要自己写导航逻辑（会点错）

⑦ Python 侧按内容特征重建消息
```

---

## 四、关键技术细节

### 4.1 模块名大小写（踩过的坑）

```
❌ 搜 'wcdb'（小写）→ 找不到
✅ 实际是 'libWCDB.so'（大写 W）
```

**代码**：

```javascript
var mods = Process.enumerateModules();
var wcdb = mods.filter(function(m) {
    return m.name.toLowerCase().indexOf('wcdb') !== -1;  // 大小写不敏感
});
```

### 4.2 反调试绕过：必须用 spawn

```python
# ❌ 直接 attach 主进程 → 进程不可见
dev.attach(pid)

# ✅ 用 spawn
pid = dev.spawn(['com.tencent.mm'])
session = dev.attach(pid)
dev.resume(pid)
```

**现象**：`dev.enumerate_processes()` 只看到 `:push` 和 `:appbrand1`，看不到主进程。

### 4.3 时序：hook 必须赶在数据库打开之前

```python
# ❌ 错误：先 resume 等启动，再注入 hook
dev.resume(pid)
time.sleep(28)                 # 等启动
script.load()                  # 太晚了！数据库已经打开了

# ✅ 正确：spawn 暂停期就注入
pid = dev.spawn([PKG])         # 微信处于暂停状态
session = dev.attach(pid)
script.load()                  # 此时注入
dev.resume(pid)                # 恢复执行，hook 已就位
```

但有个问题：**spawn 暂停期连 libc 都没加载**，`Module.findExportByName(null, 'dlopen')` 会返回 null。

**解法**：用 `setImmediate` 高频轮询，等模块出现。

```javascript
var tries = 0;
function hookAll() {
    tries++;
    var mods = Process.enumerateModules();
    var wcdb = mods.filter(m => m.name.toLowerCase().includes('wcdb'));
    if (wcdb.length === 0) {
        if (tries < 30000) setImmediate(hookAll);   // 继续等
        return;
    }
    // ... hook
}
setImmediate(hookAll);
```

**这个轮询会在 resume 后继续执行**，所以能赶在数据库打开前 hook 上。

### 4.4 拿准确的字符串长度（最关键的技巧）

**问题**：

```javascript
// ❌ readCString 会读到下一个 \0，越界
var s = ptr.readCString();     // 尾部出现乱码
```

**解法**：主动调用 `sqlite3_column_bytes` 拿长度。

```javascript
var columnBytes = new NativeFunction(
    Module.findExportByName('libWCDB.so', 'sqlite3_column_bytes'),
    'int', ['pointer', 'int']);

Interceptor.attach(columnTextAddr, {
    onEnter: function(args) {
        this.stmt = args[0];
        this.col = args[1].toInt32();
    },
    onLeave: function(retval) {
        if (retval.isNull()) return;
        var n = columnBytes(this.stmt, this.col);   // ← 关键
        if (n <= 0 || n > 16384) return;
        var bytes = retval.readByteArray(n);        // 精确读取
        send({ kind: 'val', len: n }, bytes);
    }
});
```

**这一行代码决定了能不能拿到干净的中文。**

### 4.5 消息格式

```
content = 'wxid_xxx:\n消息内容'
```

**解析**：

```python
MSG_RE = re.compile(r'^(wxid_[a-z0-9]+|\d+@chatroom|filehelper):\s*\n?(.*)$', re.S)
m = MSG_RE.match(content)
sender, body = m.group(1), m.group(2)
```

**群聊和私聊都是这个格式。**

### 4.6 时间戳拿不到（已确认的限制）

**问题**：
- 微信的 `svrTime` 是 INTEGER 列
- 但 hook `sqlite3_column_int` / `column_int64` 拿不到对应的值
- 列索引错乱（消息内容出现在 col=8，但 SQL 里是 col=4）

**原因推测**：WCDB 的 C++ 封装可能绕过了标准 API，或者 BLOB 列不触发 hook 导致索引偏移。

**解法（已采用）**：从 UI 树读时间锚点。

```python
# 微信聊天页的 br1 节点 = 时间分隔符
# 形如 '11月29日 上午9:02'、'中午12:45'
```

### 4.7 导航必须复用验证过的代码

**惨痛教训**：我写了 `input tap 540 400` 盲点，结果点进了公众号。

**正确做法**：调用 `send_v12.py` 的 `goto_list` / `parse_list` / `click_row`。

```python
import send_v12 as V
xml = V.goto_list(verbose=False)
lst = V.parse_list(xml)
tgt = next((r for r in lst if r['name'] == '群聊A'), None)
V.click_row(xml, tgt)
```

**为什么**：它处理了输入法吞返回键、父容器点击、精确匹配等所有坑。

---

## 五、可用脚本

```
scripts/wechat_read/
├── hook_final.py          ✅ 最稳定：抓消息文本（58 条）
├── extract_timeline.py    ✅ 从 UI 树抓时间锚点（28 条）
├── fuse.py                ✅ 融合两路数据 + wxid→昵称映射
├── clean_final.py         ✅ 清洗噪音，产出最终 TXT
└── 群聊A_聊天记录.txt       最终产物
```

**一键跑完整流程**：

```powershell
$py = 'python'    # 或你的 python 完整路径
& $py -X utf8 scripts\wechat_read\hook_final.py
& $py -X utf8 scripts\wechat_read\extract_timeline.py 群聊A
& $py -X utf8 scripts\wechat_read\fuse.py
& $py -X utf8 scripts\wechat_read\clean_final.py
```

---

## 六、实测数据

| 项 | 值 |
|---|---|
| 消息条数 | 58（Frida）+ 28（UI 树）→ 融合 30 条有效 |
| 时间锚点 | 6 个 |
| 昵称映射 | 2 个（联系人A、成员乙） |
| 完整流程耗时 | 约 90 秒（含微信启动 28 秒） |
| 需电脑 | ❌ 不需要 |

---

## 七、迁移到其他 App（QQ/钉钉等）

### 7.1 通用步骤

```
① 确认该 App 用什么数据库引擎
   Android 上常见：SQLCipher、WCDB、Room+SQLCipher
   
② 找对应的 .so
   qq: libsqlcipher.so / libwcdb.so
   钉钉: ?
   
③ 枚举导出符号，找 sqlite3_key / sqlite3_column_text
   
④ hook 它们
   
⑤ 用验证过的导航代码进目标会话
```

### 7.2 需要改的部分

| 项 | 微信 | QQ（推测） |
|---|---|---|
| 包名 | com.tencent.mm | com.tencent.mobileqq |
| 数据库 .so | libWCDB.so | 需实测 |
| 消息格式 | `wxid_xxx:\n内容` | 需实测 |
| 页面 id | kbq/brc/bkl | aua/mjq/mjn（已有） |

### 7.3 不该改的部分（直接复用）

```
✅ spawn + 轮询 hook 的时序方案
✅ NativeFunction 调 column_bytes 拿长度
✅ send_v12 的导航逻辑（如果是微信系）
✅ UI 树读时间锚点的方法
✅ 融合 + 清洗的 Python 代码
```

---

## 八、已知限制

| 限制 | 影响 | 可能的方向 |
|---|---|---|
| 时间戳不精确 | 只有 UI 树的时间锚点 | hook `sqlite3_column_value` 或 WCDB 的 C++ 方法 |
| 群成员昵称不全 | 只拿到发过言的 | hook contact 表查询 |
| 图片/表情只有 XML | 无法显示内容 | 需要解密 CDN 资源 |
| 每次要重启微信 | 因为必须 spawn | 研究免重启的注入方式 |
| 微信更新可能失效 | hook 点可能变 | 每次更新后重新枚举符号 |

---

## 九、最重要的三条经验

### 1. 搜索社区时必须带「已 root」

不带的话，出来的全是 PC 端方案，浪费大量时间。

### 2. 不要自己实现加密解密

我试了三轮（CPU 上跑 PBKDF2、纯 Python 实现 SQLCipher、参数测绘），全部失败。

**正确做法**：hook App 自己的解密函数，抄结果。

### 3. 导航逻辑复用，不要重写

盲点击让我点进了公众号。`send_v12` 里已经有验证过的导航，直接调用。

---

## 十、文件索引

```
scripts/wechat_read/
├── FRIDA_MOBILE_GUIDE.md     ← 本文档
├── hook_final.py             最稳定版 hook
├── extract_timeline.py       UI 树时间锚点
├── fuse.py                   数据融合
├── clean_final.py            清洗产出
├── 群聊A_聊天记录.txt          最终产物
│
├── 历史尝试（可删）
│   ├── hook_early.py         最早成功抓 key
│   ├── hook_aes_pages.py     抓解密页
│   ├── hook_exact.py         精确长度提取
│   ├── hook_blob.py          试 blob
│   ├── hook_v4.py            行分组（失败）
│   ├── hook_flat.py          扁平序列
│   └── ... 其他十几个
```
