# AGENTS.md · 给 AI 的入口

> 你是一个 agent，拿到这个仓库要干活。
> **这份文件告诉你怎么进、先读什么、别做什么、怎么判断自己做对了。**
>
> 人类读者请看 [README.md](README.md)。

---

## 一、这个仓库是什么

一台已 root 的 Android 手机，作为 AI 的「眼睛和手」。

```
计算 / 模型 / 记忆  →  本地 Windows
观察 / 操作         →  手机（通过 adb）
```

**手机不承担任何计算。** 所有逻辑在 Windows 侧，所有动作走 adb。

仓库交付的不是软件，是**判断依据**：真实踩过的坑、验证过的做法、被证伪的假设。
代码是证据，不是目的。

---

## 二、进来先做三件事

### 0. 先解决环境变量（★ 不然后面每条命令都要重设）

**这是实测中第一个卡点。** `FISH_PHONE_SERIAL` 只对当前进程有效，
而 AI 每次工具调用都是新的 shell 进程 —— 不处理的话每条命令前都要重设一遍。

```powershell
# PowerShell（如果 .ps1 能跑）
. .\scripts\fish_env.ps1

# cmd（推荐，不受 PowerShell 执行策略限制）
scripts\fish_env.cmd && python scripts/check_env.py
```

**为什么推荐 `.cmd`**：

```
PowerShell 默认执行策略是 Restricted
→ .ps1 直接 dot-source 会被拒：
    . : 无法加载文件 ... 因为在此系统上禁止运行脚本
→ 而 AI 在工具调用里改不了执行策略（Set-ExecutionPolicy 要管理员）
```

`fish_env.cmd` 会设好三样东西：

| 变量 | 作用 |
|---|---|
| `FISH_PHONE_SERIAL` | 设备序列号。改脚本顶部的默认值，或者先设好再调 |
| `FISH_PHONE_ADB` | adb 路径，自动在常见位置找 |
| `PYTHONIOENCODING=utf-8` | Windows 控制台默认 GBK，不设中文乱码、emoji 崩 |

**它还顺手解决一个坑**：有些环境（比如 DSH 沙箱）里 `python` 不在 PATH 上，
直接 `python scripts\xxx.py` 会报 `'python' is not recognized`。
`fish_env.cmd` 会找到 Python 并加进 PATH。

### 1. 跑环境自检（不碰手机）

```powershell
python scripts/check_env.py
```

它会告诉你缺什么。**输出是权威的，不要靠猜。**

退出码：

- `0` = 全部就绪
- `1` = 有阻塞项（下面会列出来）

`check_env.py` 不需要设备就能跑，只检查 Python / adb / 序列号配置。

### 2. 读现状（知道能做什么、不能做什么）

| 文件 | 读它解决什么问题 |
|---|---|
| [docs/PROGRESS.md](docs/PROGRESS.md) | 现在的能力边界、已验证 / 未验证的部分 |
| [docs/环境判据.md](docs/环境判据.md) | 环境该怎么判断、缺什么会有什么症状 |
| [docs/被证伪的假设.md](docs/被证伪的假设.md) | **哪些路走不通** —— 先看这个能省几小时 |

**不要跳过第 3 份。** 里面每一条都是「我以为 X，实测是 Y」，照着做能避开主要陷阱。

### 3. 跑单元测试（验证逻辑，不需要手机）

```powershell
python tests/test_overlap.py
```

21 个用例，全部来自真实踩坑。**必须 21/21。**

如果这里失败，说明你手上的代码有问题，不要继续。

---

## 三、能力清单：能做什么

**以下命令全部在仓库根目录执行。**

| 能力 | 命令 | 需要什么 |
|---|---|---|
| 搜索会话 / 判断当前页面 | `python scripts/chain.py locate` | 设备 |
| 发消息 | `python scripts/send_v12.py <会话名> "<内容>"` | 设备 |
| 批量发 | 见下面「批量发」 | 设备 |
| 读会话 | `python scripts/listen.py read <会话名>` | 设备 |
| 向上补读 | `python scripts/listen.py catchup <会话名> [--stop-at 文本] [--max-rounds N]` | 设备 |
| 收通知 | `python scripts/notify/wechat_notify_server.py` | 无需设备（另开进程） |
| 读完整历史 | `python scripts/wechat_read/hook_final.py` | 设备 + frida，**会重启微信** |

### 批量发

`send_burst.py` 在 `scripts/` 下，仓库根目录的 Python 找不到它。
两种写法都行：

```powershell
# 写法 1：进 scripts 目录
cd scripts
python -c "from send_burst import send_burst; send_burst('会话名', ['第一句','第二句'])"

# 写法 2：留在根目录，手动加路径
python -c "import sys; sys.path.insert(0,'scripts'); from send_burst import send_burst; send_burst('会话名', ['第一句','第二句'])"
```

**这个坑值得记**：文档里凡是列 `python -c "import xxx"` 的地方，
都要先确认 xxx 在不在 `sys.path` 里 —— 在根目录执行时，只有根目录在 path 上。

### 发消息前必须知道

```powershell
# 第一次接通时，先用 dry 模式验流程，不真发
python scripts/send_v12.py <会话名> "内容" --dry
```

`--dry` 会走完整个流程但不点发送。**这是唯一安全的验证方式。**

### 退出码与结果标记

**退出码**：

| 脚本 | 0 | 1 | 2 |
|---|---|---|---|
| `check_env.py` | 全部就绪 | 有阻塞项 | — |
| `listen.py` | 成功 | 无参数 / 缺会话名 | 进不去会话 / 读不到 |
| `send_v12.py` | 成功 | 失败 | （未实现，见下） |

**`send_v12.py` 的退出码只有 0/1，所以它额外打一行机器可读的标记**：

```
RESULT=OK missing=2
MISSING=被顶出的第一条 | 被顶出的第二条

RESULT=FAIL reason=no_such_chat
REASON_TEXT=会话不存在
```

`reason` 的取值（**这就是契约**）：

| reason | 含义 | 你该做什么 |
|---|---|---|
| `no_such_chat` | 会话名不存在 | 跑 `chain.py locate` 看有哪些 |
| `cannot_reach_list` | 回不到会话列表 | 查环境 |
| `cannot_click` | 点不到会话行 | 查环境 |
| `cannot_enter` | 进不去聊天页 | 查环境 |
| `no_input_box` | 找不到输入框 | 微信版本可能变了 |
| `input_failed` | 文字没输进去 | 输入法不是 ADBKeyboard |
| `bad_chars` | 文本含半角 `<> & "` | 换全角，或确认能接受乱码 |
| `not_verified` | 走了流程但没确认发出 | **最危险，可能是假成功** |

**解析 `RESULT=` 比解析退出码准，也比 match 中文提示稳。**
中文提示改一个字就失效，`reason` 的取值是契约，不会随便改。

---

## 四、禁止事项（硬性）

### 不要改这些

```
com.tencent.mm          微信包名，改了程序就不工作
kbq / bkl / brc / ht5   微信的 resource-id，改了就找不到元素
```

这些是**外部系统的真实标识**，不是本项目的内部命名。它们看起来「应该抽象化」，但抽象化会让程序失效。

### 不要做这些

| 禁止 | 为什么 |
|---|---|
| 重写导航逻辑 | `send_v12.py` 已处理输入法吞返回、父容器点击、精确匹配。重写会重现 14 个已知坑 |
| 自己实现 SQLCipher 解密 | 三轮失败换来的结论：hook 微信自己的查询，抄结果 |
| 用 `input tap` 盲点坐标 | 会点进公众号 / 朋友圈。必须从列表精确匹配后点击 |
| 只看返回码判断成功 | `input tap` 在非 root shell 下返回 0 但无效 |
| 跑 `scripts/wechat_pc/` | 已废弃的 PC 端方案，保留仅作失败经验 |
| 在没有 `check_env.py` 通过的情况下发消息 | 环境不对时行为不可预测 |

---

## 五、判断依据：怎么知道自己做对了

这是本仓库最核心的部分。**每条都是实测数据。**

### 发消息

| 现象 | 含义 |
|---|---|
| `missing` 非空 | **发送期间有消息被顶出可视区** —— 那些你没读到 |
| 耗时 5-7 秒 | 正常 |
| 耗时 > 15 秒 | 设备忙或界面异常，应中止 |

**`missing` 是 `send()` 最有价值的返回值。** 它不是错误，是「你漏了什么」的精确清单。

### 读消息

| `gap_level` | 含义 | 该怎么办 |
|---|---|---|
| `none` | 和上次接得上 | 正常继续 |
| `first` | 首次读取，没有可比对象 | 正常，建立基线 |
| `self` | 上次最后一条仍在屏幕 | 自己动作造成的位移，不用补 |
| `real` | **上次最后一条已不在可视区** | **真断层，需要 `catchup`** |

### 容量边界（重要）

```
UI 树只能读到可视区，实测 4-9 条（条数浮动是因为每条消息高度不同）
超出部分必须向上滚动，否则读不到
```

**4-9 是唯一有出处的数字**（`docs/test-reports/TEST_ROUND2.md` 的实测表读到
4/6/7/9 条）。如果别处看到不同数字，以这里为准，那是文档没同步。

**不要用「条数」判断是否漏读。** 正确的判据是 `before_count == after_count`
（发送前后条数相同 = 有一条被顶出去了）。

### 特殊字符

```
半角 < > & "  →  微信会静默转义成 &lt; 等，或让输入框变空
全角 ＜ ＞ ＆ ＂  →  正常
```

`check_input()` 已经拦截。**不要用 `force=True` 绕过**，除非你确认对方能接受乱码。

---

## 五·五、三个工具怎么组合（★ 这一节最容易被搞错）

**发、听、补是三个独立的动词，不是一条流水线的三个工位。**

新手（包括之前的我）会用「一问一答」的直觉去用它们：
发一条 → 听一下 → 再发一条。**这是错的。**

### 为什么必须独立

因为真实聊天不是一问一答。至少有四种场景，而且经常混着发生：

| 场景 | 你在干什么 | 该用哪个 | 不该用哪个 |
|---|---|---|---|
| **① 对方刷屏** | 你还没听，对方发了 10 条 | `listen` + `catchup` | 跟 `send` 无关 |
| **② 我刷屏** | 一口气说 8 句，中间不该插听 | `send_burst` | 不要用单条 `send` 循环 |
| **③ 边说边听** | 我说一句，对方插一句 | `send` 的 `missing` | 不要用 `send_burst` |
| **④ 只旁观** | 什么都不说，就看着 | 纯 `listen`，一次 `send` 都不调 | — |

**如果把三个工具绑成流水线（比如 send 里内置 catchup），②和④就没法做了 ——
而它们恰恰是最常见的。**

### 四种场景的标准写法

**场景 ②：我要一口气发多条**

```python
import sys; sys.path.insert(0, 'scripts')
from send_burst import send_burst

r = send_burst('会话名', ['第一句', '第二句', '第三句'])
# 实测 1.4 秒/条，比单条发快 4 倍（一次进会话，全发完）
```

**★ 但要知道**：`send_burst` **完全不做 missing 检测**。这是故意的 ——
连发期间的变化，用「前后各测一次」根本测不准（中间夹着你自己十几条消息）。

**连发漏没漏，归 `listen` 管，不归 `send_burst` 管。** 发完想确认就调一次 `listen`。

**场景 ③：我说一句，想知道对方插了什么**

```python
s = send_v12.send('会话名', '我这句话', return_info=True)
if s['missing']:
    # 打字那 5-8 秒里，这些被我的消息顶出去了
    listen.catchup('会话名', stop_at=s['missing'])
```

这是唯一一条「发 → 自动知道漏了什么」的链路。

**场景 ④：只旁观，不说话**

```python
r = listen.listen('会话名')
```

**★ 待机时不要循环调 `listen`**：

```
每 5 秒 listen 一次 → 每次完整进出会话
  · 屏幕不停闪
  · 每次进会话都标记已读，把你要观察的信号自己抹掉了
```

正确做法：**循环 dump 会话列表**（0.45 秒/次），只看预览，不进会话。
看到预览变了，再进去读一次。

**场景 ①：怀疑漏了一大段**

```python
o_u = listen.unread_count('会话名')     # 进会话前读，进来就归零

# o_u 很大（几十上百）→ 别滚了，直接 Frida
# 1-10 条缺口 → catchup 滚 1-2 次
listen.catchup('会话名', stop_at=[...], max_rounds=2)
```

### 「该不该补」的四条判据

**这四条散在不同地方，这里集中写全：**

| # | 触发条件 | 怎么做 |
|---|---|---|
| ① | `send` 返回 `missing` 非空 | 该补，锚点用 `s['missing']` |
| ② | `listen` 返回 `gap_level == 'real'` | 该补，`listen` 会自动打印 `NEXT=` |
| ③ | 进会话前 `o_u` 很大 | 该补，而且可能该跳过 catchup 直接上 Frida |
| ④ | `catchup` 滚满 `max_rounds` 还没命中 | 别滚了，上 Frida |

**代码已经会主动告诉你**：

```
RESULT=OK missing=1
MISSING=被顶出的那条
NEXT=catchup 会话名 --stop-at "被顶出的那条"     ← 看到这行就知道下一步
```

```
RESULT=OK gap=real
NEXT=catchup 会话名                                ← 同上
```

**看到 `NEXT=none` 就是没事，可以继续。**

### 补完怎么验证

```powershell
# 看状态条数（合理上限 = 补之前的条数 + 这次补到的条数）
python -c "import json,io; d=json.load(io.open('scripts/.listen_state.json',encoding='utf-8')); [print(k,len(v['messages'])) for k,v in d.items()]"
```

**超了就是合并出了问题，删掉状态文件重置**（`.listen_state.json`，会丢历史基线，不丢聊天数据）。

### 一句话

```
发：我把话放进去。它只告诉我「有没有被顶出去的」。
听：我看一眼现在什么情况。它只告诉我「接不接得上」。
补：我回头看漏了什么。它只告诉我「补到了几条」。

每个都只交代状态，不替你做决定 ——
因为「现在该干什么」只有你知道，你才知道对方那句话重不重要。
```

---

## 五·六、收消息有两条通道（★ 不知道这条就会白写一个轮询脚本）

**「听」不是只有「进去 dump 一次」。** 仓库里有两条通道，第二条是事件驱动的。

| 通道 | 怎么触发 | 成本 | 拿得到什么 |
|---|---|---|---|
| **① UI 树** | 你主动调 `listen.py read` | 0.45-1.75 秒/次 | 可视区 4-9 条全文 |
| **② 通知** | 手机收到微信通知时自动 POST | **0（不调模型）** | 一行摘要 + `[N条]` 精确条数 |

### 为什么第二条重要

**如果你要「挂着等消息」，不要写定时 dump 的循环。**

```
❌ 每 5 秒 dump 一次列表
   → 每次都要进会话（或至少 dump UI 树）
   → 屏幕闪、耗电、把未读标记抹掉
   → 而且一直空转，模型/CPU 都在跑

✅ 用 scripts/notify/ 那条链路
   → 微信收到消息 → 系统通知 → SmsForwarder → HTTP POST 到 PC
   → PC 端 wechat_notify_server.py 存成 JSONL
   → 你在需要时才去读，或者被通知唤起
```

**通知通道是事件驱动，没有轮询。**

### 完整链路（已实测跑通）

```
微信收到消息
  → 系统通知栏
  → SmsForwarder（监听器已绑定）
  → POST http://127.0.0.1:18790/     ← 走 adb reverse，不依赖 WiFi
  → wechat_notify_server.py 存 JSONL
  → 你读 /?chat=<会话名>&limit=5
```

### 部署步骤

```powershell
# 1. PC：起服务（默认只绑 127.0.0.1，配合 adb reverse 正好）
python scripts/notify/wechat_notify_server.py

# 2. USB：把手机的 18790 映射到 PC 的 18790
adb -s <serial> reverse tcp:18790 tcp:18790

# 3. 手机：SmsForwarder 通道 Webhook 填 http://127.0.0.1:18790/
#    模板填 {"chat":"[msg]"}   ← dump 读不到这个框的内容，用截图确认

# 4. 手机：规则 → 应用 → 包名 com.tencent.mm

# 5. 手机：通用设置 → 「转发应用通知」总开关    ← 默认关，最容易漏

# 6. 验证：熄屏，让群里发一条，看 /status 的 records 涨没涨
```

**★ 为什么用 adb reverse 而不是填 LAN IP**：

```
LAN IP 会因为 DHCP 变化、防火墙、AP 隔离随时失效
实测踩过：手机 ping 不通 PC，但 USB 一直连着
adb reverse 只要 USB 连着就永远通，而且不受网络环境影响
```

### 通知通道的限制

群聊里微信会把多条消息**合并成一条通知**：

```
[14条]联系人B: 最后一句话
```

`batched=14` 表示有 13 条你拿不到内容。**通知只是叫醒信号，内容仍然要进会话 dump 才拿得全。**

### 所以正确的「挂机听」是什么

```
等 → 通知通道叫醒（事件驱动，不耗资源）
  → 醒来后进会话 dump 一次（拿全文）
  → 判断 gap_level，需要就 catchup
  → 回话
  → 继续等
```

**不要自己写轮询哨兵。** 这条链路仓库里已经有了，见 `scripts/notify/` 和
`skills/06-wechat-notify`。

---

## 六、技能怎么用（重要）

`skills/` 下有 6 份 SKILL.md，是**渐进加载的判断依据**，不是文档。

### 如果你是 DSH

**用脚本挂载，不要手工复制**：

```powershell
# 挂载（默认用 junction 链接，推荐）
scripts\mount_skills.cmd

# 只看当前状态
scripts\mount_skills.cmd status

# 如果这台机器不允许 junction，退回复制模式
scripts\mount_skills.cmd copy
```

**为什么默认用链接而不是复制**：

```
复制 = 快照。你以后在仓库里改对了 SKILL.md，
       挂载点那份还是旧的，你会一直加载过期的指引。
       第二轮的测试 AI 就撞了这个：
         「我按实测修正了 skills/04-wechat-listen，但会话加载的还是旧的」

链接 = 永远读当前文件。仓库改一次就生效，不用重新复制。
```

**为什么用 junction（`mklink /J`）而不是普通符号链接**：

```
Windows 上建普通 symlink 需要管理员权限或开发者模式
而目录 junction 不需要 —— 对目录来说效果一样
```

**★ 改完 skill 要开新会话才生效。** skill 是会话启动时加载的，
不是每次调用都读。当前会话里改 SKILL.md，当前会话不会变。

**★ 挂载点可能不可写。** 如果 `.dsh\skills` 是只读的，
`mount_skills.cmd` 会链接失败并自动退回复制模式。
想确认能写：

```powershell
"probe" | Out-File "$env:USERPROFILE\.dsh\skills\_w.txt"
```

6 份的 name 分别是：

```
android-phone-hardening    环境准备、root、省电、身份统一
android-ui-automation      跨 App 的 UI 树驱动通用方法
wechat-automation          发消息（14 个坑）
wechat-listen              读消息 + 补拉（15 个坑）
wechat-history             Frida 读库
wechat-notify              通知转发
```

### 如果你不是 DSH

按需读，不要一次全读进上下文：

1. 环境有问题 → `01-phone-hardening`
2. 要操作新 App → `02-ui-automation`
3. 发消息出错 → `03-wechat-automation`
4. 读消息出错 / 漏读 → `04-wechat-listen`
5. 要拿完整历史 → `05-wechat-history`
6. 要做通知 → `06-wechat-notify`

---

## 七、依赖

```powershell
# 核心（发消息 / 读消息）—— 大部分功能只需要这一个
python -m pip install uiautomator2

# 可选（读完整历史，只影响 wechat_read）
python -m pip install frida pycryptodome
```

`requirements.txt` 里 core 档已经默认启用，frida 档是注释掉的
（因为那条路要重启微信，代价 90 秒，不是所有人都需要）。

想装全套：

```powershell
python -m pip install -r requirements.txt
```

**装完再跑一次 `check_env.py`** —— 它会检测 frida 是否可用。

---

## 八、配置

```powershell
# 设备序列号（adb devices 第一列）
$env:FISH_PHONE_SERIAL = '你的序列号'

# adb 路径（不设会自动找常见位置，再找 PATH）
$env:FISH_PHONE_ADB = 'C:\platform-tools\adb.exe'
```

**没有硬编码的设备信息。** 源码里任何 `C:\Users\...` 之类都是别人的历史残留，
如果你看到，那是 bug，应该报告。

---

## 九、平台限制

```
✅ Windows（已验证）
❌ macOS / Linux（路径用了反斜杠硬拼，未适配）
```

如果要在非 Windows 上跑，需要改所有 `os.path` 相关代码。**目前没有做。**

---

## 十、报告问题的正确方式

仓库里有 6 轮真机测试记录（`docs/test-reports/`）。如果你发现问题：

1. **先确认能不能复现** —— 一次出现可能是环境抖动
2. **记录完整命令和输出** —— 不要只说「报错了」
3. **对照 `docs/被证伪的假设.md`** —— 可能这个坑已经记过了
4. **区分「我的用法错」和「仓库的问题」** —— 退出码 1 通常是前者

---

## 一句话

```
手机是眼睛和手，Windows 是脑。
所有判断在 Windows，所有动作走 adb。

最危险的不是报错，是看起来成功。
```
