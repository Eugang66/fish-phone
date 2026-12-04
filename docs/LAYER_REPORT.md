# 微信信息接收 · 分层实测报告

> 2026-12-01 · 每层独立验证，记录到具体证据

---

## 一、拆解思路

按你的要求，把「接收信息」拆成**可独立验证的最小单元**：

```
B 层（历史）                           A 层（告知）
├─ B1 找到数据目录        ✅            ├─ A1 监听槽位可用      ✅
├─ B2 判断是否加密        ✅            ├─ A2 微信通知权限      ✅
├─ B3 进程内存可读        ✅            ├─ A3 通知数据结构      待验
├─ B4 提取主密钥          🔄 进行中      ├─ A4 连发是否合并      待验
└─ B5 解密数据库          ⏳ 待 B4      └─ A5 「显示详情」开关   待你确认
```

每一层单独成功或失败，互不阻塞。

---

## 二、B 层实测结果

### B1：找到数据目录 ✅

**实测过程**：

```
① 找微信进程
   Get-Process 显示 5 个 Weixin.exe + 9 个 WeChatAppEx.exe

② 从命令行拿路径
   "D:\ruanjian\wechat\Weixin\Weixin.exe"
   --user-lib-dir="D:\ruanjian\wechat\Weixin\4.2.1.11"

③ 搜数据目录
   <微信数据目录>   ← 找到了
```

**关键发现：有 4 个账号**

```
wxid_EXAMPLE_MEMBER_C   2026/12/1 11:51   ← 最新活跃
wxid_EXAMPLE_MEMBER_B   2026/11/30 23:53
wxid_EXAMPLE_SELF   2026/11/30 15:55
wxid_EXAMPLE_MEMBER_A   2026/11/25 19:52
```

**这印证了你的提醒**：「这个电脑有多个微信登陆过，记得自己确认」。

**选择策略**：按 `LastWriteTime` 排序，取最新的（正在使用的）。

### B2：判断是否加密 ✅

**遇到的问题**：文件被微信独占锁定，普通读取报错。

```
IOException: 文件正由另一进程使用，因此该进程无法访问此文件
```

**解决**：用 `FileShare.ReadWrite` 共享模式打开（Windows API `CreateFileW`）。

```python
FILE_SHARE_READ = 0x00000001
FILE_SHARE_WRITE = 0x00000002
CreateFileW(path, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE, ...)
```

**这是重要的可复用经验**：读运行中程序的数据库，必须用共享模式。

**结果：5 个库全部加密**

```
biz_message_0.db     25.0 MB   salt=14c753365331ba1c
message_0.db         25.0 MB   salt=628d32dd1f3266b3
message_fts.db       50.0 MB   salt=c5f2313c3d8e17d2
message_resource.db  25.0 MB   salt=74bfa1a9750de24f
weclaw.db            4.0 KB    salt=3837d8bd2e441a06
```

**关键发现：每个库的 salt 都不同。**

这验证了社区说法：微信 4.x 采用「**单一主密钥 + 每库随机 salt 派生**」架构。

```
master_key (32字节，进程内存中)
    ↓ PBKDF2-HMAC-SHA512(master_key, 库自己的salt, 256000轮)
enc_key (每库独立)
    ↓ AES-256-CBC
加密数据
```

**这意味着**：只要拿到 master_key，就能解开所有库。

### B3：进程内存可读 ✅

**这一层是决定性的。** 手机端失败就是因为这里不行。

```
Layer 1  OpenProcess                 ✅ 成功 (handle=324)
Layer 2  枚举内存区域                  ✅ 1657 个可读区域，803.7 MB
Layer 3  ReadProcessMemory           ✅ 成功
```

对比手机端：

| 平台 | 进程内存 | 结果 |
|---|---|---|
| Android 13 | 不可直接读（SELinux + ptrace 限制） | ❌ |
| **Windows** | **OpenProcess 直接成功** | ✅ |

**PC 端为什么更宽松**：
- 没有 SELinux
- 没有 Android 的 W^X 保护（微信 PC 版）
- 同一用户权限即可读

### B4：提取主密钥 🔄 进行中

**方案演进**：

**方案 A（暴力扫）**：扫描所有 32 字节高熵块作为候选

```
问题：候选可能几十万个
每个 PBKDF2-HMAC-SHA512 256000 轮 = 123 ms
10 万个候选 = 3.4 小时 ❌ 不可行
```

**方案 B（特征定位）**：先找 WCDB 特征字符串，只在这些区域附近找候选

```python
SIGNATURES = [
    b'com.Tencent.WCDB',     # WCDB 模块名
    b'Config.Cipher',         # 配置结构名
    b'cipher_page_size',      # SQLCipher 参数
    b'message_0.db',          # 库文件名
    b'db_storage',
]
```

**验证方式（关键设计）**：

```python
def verify_key(candidate):
    salt = 读数据库前16字节
    enc_key = PBKDF2-SHA512(candidate, salt, 256000)
    解密第一页
    return 解密结果以 "SQLite format 3" 开头
```

**为什么用验证而不是定位偏移**：
- 偏移随微信版本变化，不可靠
- 「能解密成功」是硬标准，版本无关

### B5：解密数据库 ⏳

等 B4 成功即可。参数已确定：

```
SQLCipher 4:
  KDF: PBKDF2-HMAC-SHA512, 256000 轮
  Salt: 数据库文件前 16 字节
  加密: AES-256-CBC
  page_size: 4096
  reserve: 80 (IV 16 + HMAC 64)
  布局: [0:16]=salt | [16:4016]=数据 | [4016:4032]=IV | [4032:4096]=HMAC
```

---

## 三、A 层实测结果

### A1：通知监听槽位 ✅ 但已被占用

```
enabled_notification_listeners:
  com.xiaomi.barrage/...NotificationMonitorService
  com.miui.securitycenter/...BubblesNotificationListenerService
```

**好消息**：Android 支持**多个**通知监听服务共存（用 `:` 分隔）。
**结论**：我们的 App 可以加进去，不冲突。

### A2：微信通知权限 ✅

```
POST_NOTIFICATION: allow
importance=4        （IMPORTANCE_HIGH，会横幅提示）
flags=0x11
groupKey=0|com.tencent.mm|712738373|null|10216
```

**通知正常工作，且有 groupKey**（这意味着可能被合并）。

### A3：通知数据结构 — 部分确认

从 dumpsys 看到的：

```
NotificationRecord(0x073eac0b:
  pkg=com.tencent.mm
  id=712738373
  importance=4
  groupKey=0|com.tencent.mm|712738373|null|10216
  number=1                          ← 消息计数
  contentIntent=PendingIntent{...}  ← 点击跳转
```

**渠道**：`message_channel_new_id`

**但 dumpsys 看不到 EXTRA_TITLE / EXTRA_TEXT**（那是 extras bundle，dumpsys 不展开）。

### A4：连发是否合并 — 待实测

**这是 A 层最大的不确定点。**

```
理论：
  onNotificationPosted 每条都回调

实际可能：
  微信用 setGroupSummary() 合并通知
  连发 5 条可能只触发 1-2 次回调
```

**必须实测验证。**

### A5：微信「通知显示消息详情」开关 — 待你确认

**微信内部设置，adb 读不到。**

路径：
```
微信 → 我 → 设置 → 新消息通知 → 通知显示消息详情
```

**这个开关决定 A 层成败**：
- 开：通知里有 `联系人A: 在吗`
- 关：通知只有 `你收到了一条消息`

**需要你手动确认。**

---

## 四、我发现的一个有利因素

微信的 `com.tencent.mm_preferences.xml` 里读到：

```xml
<boolean name="room_notify_new_msg" value="false" />
<boolean name="force_notify" value="false" />
```

**`room_notify_new_msg = false`** 可能意味着**群消息不推通知**（只显示红点）。

如果真是这样：
- ✅ 好处：群消息不会有通知洪泛
- ❌ 坏处：A 层拿不到群消息

**这需要实测确认。** 如果是这样，群消息只能靠 B 层。

---

## 五、每层的失败隔离设计

这是你强调的「多途径实现，给鱼留开发空间」：

```
A 层失败（拿不到通知）
  ↓ 不影响
B 层仍可工作（历史完整）

B 层失败（解不开密钥）
  ↓ 不影响
C 层仍可工作（用 UI 树读当前屏幕）

三层都有独立降级路径：
  A 降级 → 定时 dump UI 树轮询
  B 降级 → PC 端人工导出
  C 降级 → 只读当前窗口
```

**每层都能独立替换**，这是架构的关键。

---

## 六、待你决定的事项

### 6.1 需要你手动做的

```
□ 确认微信「通知显示消息详情」是否开启
  我 → 设置 → 新消息通知 → 通知显示消息详情

□ 确认群消息是否推通知
  看群聊有新消息时，通知栏有没有提示

□ 如果需要实测「连发合并」
  让群里某人连发 5 条，我这边观察通知回调
```

### 6.2 需要你决策的

```
□ B4 密钥提取要跑多久可接受？
   当前方案：特征定位 + 验证，预计 5-15 分钟
   如果失败：改用社区工具 wcdb-key-tool

□ A 层要不要先写个最小验证 App
   只做「收到通知 → 打印到日志」
   用来验证 A4（连发是否合并）
```

---

## 七、代码位置

```
scripts/wechat_pc/
├── probe_db.py          探测数据库加密状态 ✅
├── probe_成员己ry.py      探测进程内存可读性 ✅
├── extract_key.py       暴力扫密钥（慢，备用）
└── extract_key2.py      特征定位扫密钥（主方案）🔄

scripts/wechat_read/
├── FEASIBILITY.md       完整可行性分析
├── probe_db_key.py      手机端密钥尝试（已失败）
├── try_decrypt.py       手机端解密尝试（已失败）
└── probe_notify.py      A 层设置探测 ✅
```
