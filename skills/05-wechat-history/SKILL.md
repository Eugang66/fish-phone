---
name: wechat-history
description: 在已 root 的 Android 手机上，不依赖电脑读取微信聊天记录的方法。核心是 hook App 自己的 SQLite 查询、抄其结果，而不是自己解密数据库。含 Frida spawn 注入时序、column_bytes 取长度、三轮失败换来的教训。
whenToUse: 要把手机上的聊天记录取出来做成文本、要给新聊天 App 做同样的读取，或者正在尝试自行解密聊天数据库时。
---

# 纯手机端读取聊天记录

> 本文是**执行清单**，不是参考文档。
> 目标：在一台已 root 的 Android 手机上，不依赖电脑，读取聊天 App 的聊天记录。
> 基线：小米 8（dipper / HyperOS / Android 13 / Magisk 30.7）· 微信 8.0.80。

---

## 使用前必读

**核心是「抄」而不是「解」：**

```
❌ 不要试图自己解密数据库
✅ hook App 自己的查询，抄它的结果
```

用三轮失败换来的结论：**自己实现 SQLCipher 解密几乎不可能，hook 一遍就拿到了。**

理由：App 已经把数据解密好、解析好了。你要做的不是复制它的密码学，
而是**在它把结果交给自己 UI 的那一刻，也接一份**。

---

## 阶段 0：环境自检

```
□ 设备已 root？
    adb shell su -c id                → 应有 uid=0

□ frida-server 在跑？
    adb shell su -c "ps -A | grep frida"
    没有 → adb shell su -c "nohup /data/local/tmp/frida-server &"

□ frida-python 版本和 server 匹配？
    python -c "import frida; print(frida.__version__)"
    adb shell su -c "/data/local/tmp/frida-server --version"
    两个版本号必须一致

□ 屏幕亮着？
    adb shell dumpsys power | grep mWakefulness   → Awake
```

**版本不匹配会报 `ProtocolError`，错误信息非常难懂，先排除这一项。**

---

## 阶段 1：确认目标 App 的数据库引擎

```
□ 找到 App 的库文件
    adb shell su -c "ls /data/data/<pkg>/lib/"

□ 找 sqlite 相关
    常见名字：libWCDB.so / libsqlcipher.so / libsqlite.so
    注意大小写！微信是 libWCDB.so（大写 W）

□ 用 frida 枚举导出符号，确认有 sqlite3_key
    （见阶段 3 的脚本）
```

**如果找不到 `sqlite3_key`**：说明用了自定义加密，需要换 hook 点，
例如 `sqlite3_file_control`。

---

## 阶段 2：spawn 模式注入

```
□ 必须用 spawn，不能直接 attach

    原因：微信/QQ 主进程在 frida 的 enumerate_processes 里不可见
          （反调试，只暴露 :push / :appbrand 等子进程）

    pid = dev.spawn([PKG])
    session = dev.attach(pid)
    script.load()          ← 在 resume 之前注入
    dev.resume(pid)
```

**关键时序**：hook 必须在数据库打开之前就位。

---

## 阶段 3：等模块加载（高频轮询）

```
□ spawn 暂停期连 libc 都没加载
    所以 Module.findExportByName(null, 'dlopen') 会返回 null
    不能靠 dlopen hook

□ 用 setImmediate 高频轮询

    var tries = 0;
    function hookAll() {
        tries++;
        var mods = Process.enumerateModules();
        var target = mods.filter(m => m.name.toLowerCase().includes('wcdb'));
        if (target.length === 0) {
            if (tries < 30000) setImmediate(hookAll);
            return;
        }
        // 找到了，开始 hook
    }
    setImmediate(hookAll);
```

**为什么这能工作**：脚本在 `resume` 后继续在目标进程里执行，
轮询会一直跑到模块出现为止，那时数据库还没打开。

---

## 阶段 4：hook 查询接口

```
□ 优先 hook sqlite3_column_text（拿文本）

    var columnBytes = new NativeFunction(
        Module.findExportByName(modName, 'sqlite3_column_bytes'),
        'int', ['pointer', 'int']);

    Interceptor.attach(columnTextAddr, {
        onEnter: function(a) {
            this.stmt = a[0];
            this.col = a[1].toInt32();
        },
        onLeave: function(rv) {
            if (rv.isNull()) return;
            var n = columnBytes(this.stmt, this.col);   // ← 关键！
            if (n <= 0 || n > 16384) return;
            send({kind: 'val', len: n}, rv.readByteArray(n));
        }
    });

□ 同时 hook sqlite3_column_int / column_int64（拿数字，如时间戳）

□ 同时 hook sqlite3_prepare_v2（记录 SQL，用于判断查询类型）
```

**`column_bytes` 那一行是关键**：不拿长度就会读到越界乱码。

---

## 阶段 5：导航到目标会话

```
□ 绝对不要用 input tap 盲点

    犯过这个错：input tap 540 400 → 点进了公众号

□ 复用带校验的导航代码

    1. classify() 确认在列表页
    2. parse_list() 拿到会话列表，精确匹配名字（== 不是 in）
    3. click_row() 点父容器（不是文字节点）
    4. wait_for() 确认到了聊天页
```

**导航要复用已经验证过的实现，不要临时写一套盲点坐标。**

---

## 阶段 6：数据重建

```
□ 消息格式（微信）

    content = 'wxid_xxx:\n消息内容'

□ 提取

    MSG_RE = re.compile(
        r'^(wxid_[a-z0-9]+|\d+@chatroom|filehelper):\s*\n?(.*)$', re.S)
    m = MSG_RE.match(content)
    sender, body = m.group(1), m.group(2)

□ 不要去重过早
    同一个人可能发相同的话，用 (sender, content) 去重会误删

□ 时间戳从 UI 树补
    微信聊天页 br1 节点 = 时间分隔符（'中午12:45'、'11月29日 上午9:02'）
```

---

## 阶段 7：昵称映射

```
□ 从 UI 树拿
    聊天页的 brc 节点 = 发送者昵称
    按 y 坐标和 bkl（消息）配对

□ 建立映射表
    wxid_xxx → 昵称
    然后回填到所有消息
```

**为什么必须先做这步**：原始数据里只有 `wxid_EXAMPLE_SELF` 这类标识，
人（和模型）都读不懂「谁在说话」。映射后数据才可用。

---

## 绝对不要做的事

```
✗ 试图自己实现 SQLCipher 解密
    我试了三轮全失败（PBKDF2 参数、页格式、KDF 都试过）

✗ 用 input tap 盲点
    会点进公众号、朋友圈等无关页面

✗ 用 readCString 读字符串
    会越界，尾部乱码。必须用 column_bytes + readByteArray

✗ 直接 attach 主进程
    反调试会让进程不可见。必须 spawn

✗ 搜小写 'wcdb'
    微信是 'libWCDB.so'。用 toLowerCase() 匹配

✗ 在 resume 之后才注入 hook
    那时数据库已经打开了，sqlite3_key 不会再调用

✗ 用 Activity 名判断页面
    微信所有页面都是 LauncherUI

✗ 假设列索引固定
    实测消息内容出现在 col=8，而 SQL 里是 col=4（BLOB 列导致索引错乱）
```

---

## 故障排查

```
问题：dev.enumerate_processes() 看不到主进程
→ 用 spawn 模式

问题：Module.findExportByName 找不到符号
→ 用 enumerateExports() 遍历，按名字匹配
   （findExportByName 可能因符号隐藏失效）

问题：hook 上了但拿不到值
→ 检查是不是 spawn 暂停期注入的
→ 检查 column_bytes 是否被调用
→ 检查是否过滤掉了（stmt 跟踪可能在 finalize 时失效）

问题：字符串尾部乱码
→ 必须用 column_bytes 拿长度

问题：点进了公众号/朋友圈
→ 停止盲点，用带校验的导航
```

---

## 搜索社区的正确姿势

```
□ 必须带「已 root」这个前提

    ❌ "微信聊天记录导出"        → 全是 PC 端工具
    ✅ "wechat android decrypt root"
    ✅ "frida wechat sqlite3_key"
    ✅ "android wechat hook 数据库"

□ 最有价值的项目

    chainlesschain/chainlesschain    完整 runbook
    TANGandXUE/wcdb-key-tool         PC 端密钥提取

□ 判断项目是否适用

    看它有没有 "android" + "root" + "frida"
    只写 "PC" / "Windows" / "Mac" 的一律不适用
```

**这条本身是个通用教训**：带着「已 root + 手机端」这个约束去搜，
否则搜到的全是 PC 端工具，而 PC 端和手机端的权限模型完全不同。

---

## 迁移到新 App 的检查表

```
□ 1. 找出 App 的数据库 .so
□ 2. enumerateExports 找 sqlite3_key / sqlite3_column_text
□ 3. 确认消息格式（可能不是 'wxid:\n内容'）
□ 4. 找到会话列表和聊天页的 resource-id
□ 5. 复用 spawn + 轮询 + column_bytes 的核心逻辑
□ 6. 复用已有的导航代码（如果有）或新写一套带验证的
```

---

## 分层边界（实测）

读取能力可以拆成互不阻塞的三层，任一层失败不影响其他层：

```
A 层（告知）  通知栏能读到「谁说话了」
              ✅ 可读 title / text / number
              ⚠️ 群聊内容会漏，合并通知会覆盖
              → 做「告知」够用，做「完整记录」不够

B 层（历史）  直接读数据库 / hook 查询
              ✅ 完整、连贯、不需要实时
              → 这是本文档的方法

C 层（记忆）  总结成日志
              ⏳ 依赖 B 层的文本输出
```

**设计要点**：A 层失败不影响 B 层，B 层失败不影响 C 层。
每层都要有独立降级路径，不要做成一条必须全通的链。
