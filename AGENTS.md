# AGENTS.md · 给 AI 的入口

> 你是一个 agent，拿到这个仓库要干活。
> **这份文件告诉你怎么进、先读什么、别做什么、怎么判断自己做对了。**
>
> 人类读者请看 [README.md](README.md)。

---

## 零、你现在是什么身份

**操作者。** 不是维护者，不是作者，不是来改进这个项目的。

```
你的工作：用现成的工具，把事做完。
不是你的工作：优化它、补全它、重新设计它、或者写一个「更好的版本」。
```

这个仓库里的工具**已经在真机上跑通了**。你遇到的「它做不到」，
九成是环境问题或用法问题，不是它真的缺功能。

**判断自己越界了没有，只看一条**：

```
scripts/ 下多了一个原来的 MANIFEST.txt 里没有的 .py 文件
  → 你越界了。
```

`tests/check_manifest.py` 会把这个判红。**红了就说明你自己写了一个工具。**

想自己写之前，先走[第九节](#九失败两次之后怎么办-这条决定了你会不会白干几小时)的「失败两次」流程。
**不是不让你写，是让你先证明现成的确实做不到。**

---

## 一、这个仓库是什么

一台已 root 的 Android 手机，作为 AI 的「眼睛和手」。

```
计算 / 模型 / 记忆  →  本地 Windows
观察 / 操作         →  手机（通过 adb）
```

**手机不承担任何计算。** 所有逻辑在 Windows 侧，所有动作走 adb。

具体能做什么、每条命令怎么调，见 [第三节](#三能力清单能做什么)。
**那张表就是全部答案。表里有的，不要自己再实现一遍。**

---

## 二、开工前：四步，按顺序

这四步每次新会话都要走。**跳过任何一步，后面的结果都不可信。**

### 第 1 步：解决环境变量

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
| `FISH_PHONE_ADB` | adb 路径，自动在常见位置找（含 `%USERPROFILE%` 下的可移植写法） |
| `FISH_PHONE_PYTHON` | Python 路径，顺便加进 PATH |
| `PYTHONIOENCODING=utf-8` | Windows 控制台默认 GBK，不设中文乱码、emoji 崩 |

**它还顺手解决一个坑**：有些环境（比如 DSH 沙箱）里 `python` 不在 PATH 上，
直接 `python scripts\xxx.py` 会报 `'python' is not recognized`。
`fish_env.cmd` 会找到 Python 并加进 PATH。

**★ 设备序列号不用手填 ★**

```
只连了一台设备 → check_env.py 自动识别
连了多台        → check_env.py 会把候选列出来，让你选
```

**要固定某台**，在调用前设好：

```powershell
$env:FISH_PHONE_SERIAL = '你的序列号'
```

（这个自动识别是第八轮加的。之前序列号写死在 fish_env 里，
换台机器整个包就是坏的 —— 现在仓库里没有任何写死的设备信息。）

### 第 2 步：跑环境自检（不碰手机）

```powershell
python scripts/check_env.py
```

它会告诉你缺什么。**输出是权威的，不要靠猜。**

退出码：

- `0` = 全部就绪
- `1` = 有阻塞项（下面会列出来）
- `2` = **可用，但有警告**（比如通知服务没起 —— 不影响发消息和读消息）

`check_env.py` 不需要设备就能跑，只检查 Python / adb / 序列号配置。
**它自己会把 adb server 拉起来**，所以「frida 报设备未就绪」不是设备问题。

### 第 3 步：建立基线（★ 第一次必须做，每个会话做一次）

```powershell
python scripts/history.py --import --chat <会话名>
```

**为什么必须先做这一步**：`listen` 判断「接不接得上」靠的是「上次读到哪里」。
状态为空时这个判断不成立 —— 它会说 `gap_level=first`，
而 `catchup` 在没有锚点的情况下**必然失败**（`connected=False`，怎么滚都接不上）。

```
不建基线就 catchup  =  让一个不知道起点在哪的人「往回走」。
                      他只能一直走到没力气。
```

`history.py` 做三件事：

1. 读 `wechat_read/` 下的历史产物（没有就明确报错，告诉你怎么生成）
2. 归一成纯文本（xml 表情图片换成 `[图片]` 这类占位符，不丢位置）
3. 写进 `scripts/.listen_state.json` 作为初始锚点

前置条件是先跑过一次 hook（**会重启微信，约 90 秒**）：

```powershell
python scripts/wechat_read/hook_final.py <会话名>     # 会话名现在可以直接传
python scripts/wechat_read/clean_final.py              # 可选，清洗成纯文本
```

`hook_final.py` 认三种写法，效果一样：

```
python scripts/wechat_read/hook_final.py 群聊A
python scripts/wechat_read/hook_final.py --chat 群聊A
（改文件里的 TARGET = '群聊A' 也仍然有效）
```

**不传会话名会直接停下来问**，不会对着占位符空跑。

> ★ 为什么这次加了命令行参数（第四轮测试发现）★
> 原来只能改文件里的 `TARGET`，而本节表格写的是
> `python scripts/wechat_read/hook_final.py` —— 照表格敲就会空跑。
> **表格才是大多数人照着抄的地方**，所以两种方式都得能走。

`history.py` 两个产物都能直接读，跳过清洗也行。

想先看会导入多少条，不写文件：

```powershell
python scripts/history.py --import --chat <会话名> --dry
```

看已经有哪些基线：

```powershell
python scripts/history.py --status
```

**这一步之后，`catchup` 才有意义。** 之前它只是「假装在补」。

```
不做也可以，接受这个后果：
  · 第一次读永远 gap_level=first
  · 想往回补只能靠 o_u 大 → 上 Frida，或者滚很多次
  · 但你知道原因了，不要以为是工具坏了
```

### 第 4 步：跑自检（验证逻辑，不需要手机）

```powershell
python tests/test_overlap.py     # 21 个用例，必须 21/21
python tests/test_guards.py      # 16 个用例，必须 16/16（「看起来成功」的防线）
python tests/check_docs.py       # 文档和代码是否同步
python tests/check_manifest.py   # 工具清单是否被改动
```

四个全绿再开工。**任何一个红，说明你手上的东西和文档不一致，先修它。**

`test_overlap.py` 的用例全部来自真实踩坑，不是构造的。失败通常意味着
有人改了 `overlap.py` 的合并逻辑 —— 那是最容易改出 8 倍膨胀的地方。

`test_guards.py` 从第六轮开始，专测**「不报错的错」**：

```
空串发送报成功 / --dry 和真发输出一样 /
o_u 有未读却报安静 / 没基线空滚还报 OK

这些坑异常抓不到，真机跑也未必发现 —— 只能靠断言。
```

为什么单独立一个文件：上一轮修了 `loop()` 却漏了 `one_shot()`，
同一类 bug 在同一个提交里一错一对。**判据类的东西必须用用例钉死，
否则每次修都只修一半。**

---

## 三、能力清单：能做什么

**以下命令全部在仓库根目录执行。**

| 能力 | 命令 | 需要什么 |
|---|---|---|
| 建立基线（★ 第一次必做） | `python scripts/history.py --import --chat <会话名>` | 先跑过一次 hook |
| 看已有基线 | `python scripts/history.py --status` | 无 |
| 搜索会话 / 判断当前页面 | `python scripts/chain.py locate` | 设备 |
| 回会话列表 | `python scripts/chain.py list` | 设备 |
| 发消息 | `python scripts/send_v12.py <会话名> "<内容>"` | 设备 |
| 批量发 | 见下面「批量发」 | 设备 |
| 读会话 | `python scripts/listen.py read <会话名>` | 设备 |
| 向上补读（补历史） | `python scripts/listen.py catchup <会话名> [--stop-at 文本] [--max-rounds N]` | 设备 |
| 追平最新（补 missing） | `python scripts/listen.py catchup <会话名> --forward [--stop-at 文本]` | 设备 |
| 收通知 | `python scripts/notify/wechat_notify_server.py` | 无需设备（另开进程） |
| 等新消息（叫醒我） | `python scripts/watch.py --once` | 通知服务在跑 |
| **门铃（等到了就退出）** | `python scripts/wait_wake.py --peek` | 通知服务在跑 |
| 确认「真的没人找我」 | `python scripts/watch.py --once --peek` | 设备（多一次列表 dump） |
| 读完整历史 | `python scripts/wechat_read/hook_final.py <会话名>` | 设备 + frida，**会重启微信** |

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
| `check_env.py` | 全部就绪 | 有阻塞项 | **可用，但有警告** |
| `listen.py` | 成功 | 无参数 / 缺会话名 | 进不去会话 / 读不到 |
| `send_v12.py` | 成功 | **确定失败**（可以重发） | **不确定**（`not_verified`，先去看） |

**★ `send_v12.py` 的退出码 2 和 1 是两回事 ★**

```
1 = 确定失败   →  真没发出去，重发是安全的
2 = 不确定     →  not_verified，可能已经发出去了
                  正确动作是回会话看一眼，不是重发
```

第四轮之前这两个都是 1，于是调用方看到非 0 就重发 ——
**而其中一半的情况消息其实已经发出去了**（第三轮「同一句发两遍」的成因）。

**`send_v12.py` 除了退出码，还打一行机器可读的标记**（信息更全）：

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
| `empty_content` | 内容是空串 | 调用方的 bug，检查变量取到值没有 |

**★ `--dry` 打的是 `RESULT=DRY`，不是 OK ★**（第六轮加的）

```
RESULT=DRY     走完了流程但**没点发送** → 消息没有发出去
```

以前 dry 和真发的输出**逐字节一样**，都是 `RESULT=OK`。
于是 AI 常犯两种错：以为消息真发出去了，或者把它当成「已经通知过对方」。

**看到 `DRY` 的正确理解**：环境通、流程对、**但什么都没发**。

---

**`listen.py` 的 `RESULT`**（和 `send_v12.py` 的不是同一套）：

| RESULT | 含义 | 你该做什么 |
|---|---|---|
| `OK` | 读到了 / 补上了 | 继续 |
| `OK gap=real` | 读到真断层 | 按 `NEXT=` 补 |
| `NOT_CONNECTED` | **catchup 滚了但没接上** | 不是成功。看 `NEXT=` |
| `NO_BASELINE` | **没有基线，滚了也没用** | 先建基线（第六轮：以前直接空滚还报 OK） |
| `FAIL reason=...` | 进不去会话等 | 看 `REASON_TEXT=` |

```
RESULT=NOT_CONNECTED 和 RESULT=NO_BASELINE 都是**非零退出码**。
它们是诚实边界的一部分：滚了没接上，就不叫成功。
```

**解析 `RESULT=` 比解析退出码准，也比 match 中文提示稳。**
中文提示改一个字就失效，`reason` 的取值是契约，不会随便改。

> ★ `not_verified` 收到之后，先别重发 ★
> 它有两种可能：**真没发出去**，和**发出去了但没确认**。
> 区分办法是**回会话看最后一条是不是你的**：
>
> ```
> 最后一条是你的  → 发出去了，别重发（重发就是「同一句发两遍」）
> 最后一条不是你的 → 真没发出去，可以重发
> ```
>
> **判据本身曾经被污染过**（2026-12-07 修）：
> 空输入框的 `text` 是 hint 文本（`'可按住 转文字'`），
> 导致 `not box_now` 恒为 False —— **每条真发成功的消息都报 `not_verified`**。
> 现在用 `text == hint` 判断「框是不是真的空了」，两个方向都实测过。
> 详见 `inner/03-读.md` 和假设 25。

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

**4-9 是唯一有出处的数字**（`inner/案例/test-reports/TEST_ROUND2.md` 的实测表读到
4/6/7/9 条）。如果别处看到不同数字，以这里为准，那是文档没同步。

**不要用「条数」判断是否漏读。** 正确的判据是 `before_count == after_count`
（发送前后条数相同 = 有一条被顶出去了）。

### 特殊字符

```
半角 < > & "  →  微信会静默转义成 &lt; 等，或让输入框变空
全角 ＜ ＞ ＆ ＂  →  正常
```

`check_input()` 已经拦截。**不要用 `force=True` 绕过**，除非你确认对方能接受乱码。

### ★ 别拿通知 body 当 catchup 锚点 ★

```
第八轮实测：联系人B连发两条，微信合并成一条通知。
通知 body 给的是「在吗在吗，收到请回答」，
但会话里的真实顺序是「在吗在吗，收到请回答」在前、「在吗在吗」在后。

→ 合并通知里「后到的消息反而显示在前」。
→ 拿通知 body 当 --stop-at 锚点，可能停在错误的位置。
```

**该用什么当锚点**：`send()` 返回的 `missing`（那是屏幕上真实的位置），
或者 `listen.py read` 输出里的原话。

**通知 body 只适合当「有人说过话」的线索，不适合当位置锚点。**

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
# 默认发完回列表（go_home=True），恢复通知通道
```

**★ 但要知道**：`send_burst` **只做粗略的尾部检测**。连发期间的变化，
用「前后各测一次」根本测不准（中间夹着你自己十几条消息）。

```
它会告诉你：进会话前在屏幕上的那些，发完还有几条不在屏幕上了
它不会告诉你：这十几秒里对方到底说了什么
```

**★ 发完会回列表（`go_home=True`），这一点很重要 ★**

```
微信在前台盯着某个聊天页时，该会话的系统通知会被撤回。
连发的十几秒里，UI 树没在读、通知也被撤回 —— 两条通道同时断。
回家只多花约 1.5 秒，但把通知通道恢复了。
```

**连发漏没漏，最终还是归 `listen` 管。** 发完想确认就调一次 `listen`。

**场景 ③：我说一句，想知道对方插了什么**

```python
s = send_v12.send('会话名', '我这句话', return_info=True)
if s['missing']:
    # 打字那 5-8 秒里，这些被我的消息顶出去了
    # ★ forward=True 不能省 —— 这些消息比状态尾部新
    listen.catchup('会话名', stop_at=s['missing'], forward=True)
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
| ① | `send` 返回 `missing` 非空 | 该补，锚点用 `s['missing']`，**必须加 `--forward`** |
| ② | `listen` 返回 `gap_level == 'real'` | 该补，`listen` 会自动打印 `NEXT=` |
| ③ | 进会话前 `o_u` 很大 | 该补，而且可能该跳过 catchup 直接上 Frida |
| ④ | `catchup` 滚满 `max_rounds` 还没命中 | 别滚了，上 Frida |

**★ 判据① 必须加 `--forward`，这是第四轮测试踩出来的 ★**

```
missing 是「发送期间被顶出去的」→ 它们比状态尾部**更新**
不加 --forward → catchup 走「补更旧的历史」那条分支
                → 最新消息被插到状态最前面
                → 尾部退回旧消息
                → 下一次 listen 必然 gap=real
                → 又提示 catchup → 脏状态自我繁殖
```

**代码已经会主动告诉你**：

```
RESULT=OK missing=1
MISSING=被顶出的那条
NEXT=catchup 会话名 --forward --stop-at "被顶出的那条"     ← 带着 --forward
```

```
RESULT=OK gap=real
NEXT=catchup 会话名                                ← 这条不需要 --forward
```

**看到 `NEXT=none` 就是没事，可以继续。**

**★ 怎么发现状态已经脏了 ★**

条数检查看不出来（44→51 很正常）。要看**尾部**：

```powershell
python -c "import json,io; d=json.load(io.open('scripts/.listen_state.json',encoding='utf-8')); [print(k, '尾部=', v['messages'][-1]['text'][:30]) for k,v in d.items()]"
```

**尾部必须是最新的那条。** 如果尾部是你早就在聊的旧话题，
而新消息跑到了数组开头 —— 状态反了，用 `listen.py read` 正向追一次修复。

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

**★ reverse 什么时候会丢（两种环境，两种结果 —— 别只看一种）★**

这个结论**取决于 adb server 会不会被回收**，所以必须分环境说：

```
环境 A：普通桌面 / 自己开的终端
  同一台机器上连续三次独立工具调用 → reverse 三次都还在 ✅
  （2026-12-07 实测）
  adb kill-server 之后 → 空了 ❌
  重新 adb reverse ... → 又在了 ✅

环境 B：DSH 沙箱 / CI / 容器这类「每次调用一个新进程」的环境
  每次工具调用结束时 adb daemon 被回收 → reverse 跟着没了 ❌
  （第六轮实测：调用 1 设好了，调用 2 的 --list 是空的，
    stderr 里明确写着 `* daemon not running; starting now at tcp:5037`）
  所以在这种环境里，**reverse 必须和消费者在同一次调用里做**
```

**为什么会有两种结果**：

```
reverse 是 adb **server 侧**的状态
  → server 活着，就一直有效，跨多少次工具调用都行
  → server 被回收 / 重启（kill-server、换 adb 版本、沙箱回收进程）就没了
```

**所以你不需要记「哪种说法对」—— 用这条命令问当前环境**：

```powershell
adb reverse --list
# 打出: UsbFfs tcp:18790 tcp:18790  → 现在有，可以用 ✅
# 打出空                          → 现在没有，要补：
#                                    adb reverse tcp:18790 tcp:18790
```

**关键不是「设一次就永久有效」，而是「用之前查一下」。**
`check_env.py` 已经把这个检查内置了（通知服务在跑时会查 reverse），
所以正常流程里不用你手动记。

**`scripts/notify/start-server.bat` 会自动做这一步**，
并明确打印成功还是失败 —— 失败时会告诉你怎么补。
在环境 B 里，它是每次起服务时补一次，正好对。

### 通知通道的限制

群聊里微信会把多条消息**合并成一条通知**：

```
[14条]联系人B: 最后一句话
```

`batched=14` 表示有 13 条你拿不到内容。**通知只是叫醒信号，内容仍然要进会话 dump 才拿得全。**

### 所以正确的「挂机听」是什么

```
等 → watch.py 叫醒（只读本地文件，不碰手机）
  → 醒来后进会话 dump 一次（拿全文）
  → 判断 gap_level，需要就 catchup
  → 回话
  → 继续等
```

**★ watch 只负责「叫醒」，不负责「调度」★**

```
watch.py 的职责边界：
  · 它负责：等、发现、把「发生了什么」整理成一段能读懂的话
  · 它不负责：替你决定读不读、怎么读、回不回

「叫醒一个 AI 会话，把 watch 的输出递进去，让模型自己决定下一步」
是**编排层**的事 —— 在 DSH 里属于插件能力，不在这些脚本里。
脚本能做的就是「把输出准备好」，然后结束。
```

这个边界是有意的：如果脚本里写死「叫醒后必须读」「读完必须回」，
模型就没有判断空间了 —— 而「这句话重不重要、要不要回」只有模型知道。

**★ 但 watch.py 的 loop 模式对 AI 等于隐身（第八轮）★**

```
watch.py 的循环会一直打印 WAKE，但它永远不结束。
而 AI 只在「后台任务结束」时才会收到通知：

    消息来了 → watch 打印 WAKE → 任务还在跑 → AI 一无所知

所以挂机要用 wait_wake.py：**等到有新东西就打完报告立刻退出**，
用「进程结束」触发 AI 醒来。
```

```powershell
# 你想确认一次链路通不通（第一次一定要这样用）
python scripts/watch.py --once

# 挂机等门铃（★ 加 --peek，否则通知盲区会哑火）
python scripts/wait_wake.py --peek
```

**★ 为什么必须加 --peek，这是第八轮实测的教训 ★**

```
22:13-22:19 联系人B连发 7 条，微信在聊天页/前台 → 该会话通知被撤回
→ 只轮询磁盘的门铃一次都没醒 → AI 以为没人说话

开了 --peek 之后同一条链路 30 秒内叫醒，read 读到 10 条，回复成功。
```

**主通道是通知，副通道是 o_u，两条都开着才算「门铃」。**
反过来也成立（这是第八轮的判据）：**只有辅有反应、主没反应，就是主坏了。**

门铃退出码就是契约（0 有动静 / 3 超时 / 4 链路断 / 5 门铃关闭）。
默认不自动关门，想设用 `--max-idle-hours N`。

`watch.py` 就是前面那个「叫醒器」，它把「挂着等」变成了可执行的东西：

**它叫醒你的不是一行裸 JSON，而是一段已经读懂的话**：

```
┌─ 有动静 ──────────────────────────────────────────
│ 会话    联系人B
│ 说了    联系人B: 最后一句
│ 通知    14 条合并成一条 —— 有 13 条内容拿不到
│         （不是丢消息，是通知天然只带最后一句）
│
│ 我上次读到  '昨天那事我再想想'  12-07 13:35
│ 基线       1 条
│ 这条       基线里没有 —— 是新的
│
│ 下一步  python scripts/listen.py read 联系人B
└──────────────────────────────────────────────────
RESULT=WAKE n=1
```

**中间那三行是关键**：它读了 `.listen_state.json`，所以能告诉你
「这条到底是不是你还没读过的」。没有基线的叫醒只会告诉你「有动静」，
你还是得自己判断 —— 那就没省下功夫。

**注意 `RESULT=NOLINK`**：它不是说「没人找你」，是说**通知链路根本没通**。
分不清这两件事，你会以为世界很安静。

### 通知通道有盲区 → `--peek` 是第二只眼睛

```
通知通道的天生盲区：
  你正开着某个会话时，那个会话的通知会被系统撤回。
  于是通知沉默、watch 报安静 —— 而手机上有 6 条未读。
```

`o_u`（会话列表上的未读角标）恰好补这个盲区：只要没进去读过，数字就在。
但读它必须 dump 一次会话列表（**实测约 1.6 秒，会碰手机**），
这会打破 watch「0 次 adb、不闪屏」的性质。所以分两档：

```powershell
python scripts/watch.py --once            # 默认：只读磁盘，0 成本，可挂机
python scripts/watch.py --once --peek      # 额外查一次 o_u，确认「真的没人找我」
```

**--peek 的输出长这样**：

```
┌─ 没等到通知 ────────────────────────────────────────
｜ o_u    列表上所有会话都没有未读角标
｜        （这是「确认安静」的唯一证据 —— 通知通道给不了）
└──────────────────────────────────────────────────
RESULT=IDLE
```

**★ IDLE 和 UNKNOWN 必须分开（第四轮测试的教训）★**

```
RESULT=IDLE      通道读到了，且确实没有新东西   → 这是一个证据
RESULT=UNKNOWN   通道不全，我不知道             → 这不是「没人找你」
RESULT=NOLINK    根本没有数据源                 → 通知链路没通
```

原来两种情况都打 `IDLE`，于是「不知道」被读成了「安静」。
**这正是本项目一直在防的「看起来成功」，只不过这次发生在通知通道上。**

**★ 轮询的是磁盘，不是手机。** 这是它能挂着跑的原因 ——
0 次 adb、不闪屏、不抹未读。加了 `--peek` 才会碰手机。

**不要自己写轮询哨兵。** 这条链路仓库里已经有了，见 `scripts/watch.py`、
`scripts/notify/` 和 `skills/06-wechat-notify`。

---

## 六、技能怎么用（重要）

`skills/` 下有 6 份 SKILL.md，是**渐进加载的判断依据**，不是文档。

**★ 但先读这一句 ★**

```
skills/ 是「出问题时的依据」，不是「用工具的说明书」。
日常操作不需要读它们 —— 本文件第三节的表就是全部答案。
```

### 按需读，不要通读

| 症状 | 读哪份 |
|---|---|
| 环境有问题（adb 连不上、root 被检测、通知收不到） | `01-phone-hardening` |
| 静默失败（点了没反应、读到的文字是空的、进错页面） | `02-ui-automation` |
| 发消息出错（返回 OK 但对方没收到、发给了公众号、连发丢消息） | `03-wechat-automation` |
| 读消息出错（gap=real 补不上、条数不对劲、读后通知静默） | `04-wechat-listen` |
| 要拿完整历史 | `05-wechat-history` |
| 通知链路不通 | `06-wechat-notify` |

### 如果你的宿主支持「技能挂载」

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

**★ 挂载点可能不可写。** 如果挂载目录是只读的，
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

### ★ 挂机用 wait_wake.py，不是 watch 的循环 ★

```
watch.py 的循环会一直打印 WAKE，但它永远不结束。
而 AI 只在「后台任务结束」时才会收到通知：

    消息来了 → watch 打印 WAKE → 任务还在跑 → AI 一无所知

所以常驻循环对 AI 等于隐身。
wait_wake.py 反过来：等到有新东西就打完报告立刻退出，
用「进程结束」触发 AI 醒来。
```

```powershell
# 挂机等门铃（★ 加 --peek，否则通知盲区会哑火）
python scripts/wait_wake.py --peek
```

退出码就是契约：`0` 有动静 / `3` 超时（安静）/ `4` 链路断（**不知道**）/ `5` 门铃关闭。

**★ 3 和 4 必须区别对待 ★**

```
3 = 确认安静（一个证据）→ 不必唤醒
4 = 链路坏了（不知道）  → 这是故障，不是「没人找你」
合并处理 = 把「链路坏了」当成「没人找你」—— 本项目最怕的那种错。
```

### ★ 想知道怎么给别的宿主做适配 ★

看 [`inner/插件接口.md`](inner/插件接口.md) —— 那份文档说明：
工具层和插件层怎么分、插件只需要知道哪三件事、以及怎么移植到别的 App。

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

**序列号不用手填**：`check_env.py` 会列出它找到的设备 ——
只连了一台就自动识别，多台则列出候选让你选。

**没有硬编码的设备信息。** 源码里任何 `C:\Users\...` 或写死的序列号，
都是别人的历史残留 —— 如果你看到，那是 bug，应该报告。
（第八轮就抓到过 fish_env 里写死了别人的 adb 路径和序列号。）

---

## 九、失败两次之后怎么办（★ 这条决定了你会不会白干几小时）

你已经试了两次，都没成。**这是整份文档最重要的一节。**

### 先确认「失败」的严格定义

```
同一个命令，用下面第三节写的同一种用法，连续两次没有得到预期结果。
```

**数一数哪些不算：**

```
参数写错 / 会话名打错       → 用法错，改参数重试（这叫第一次没写对，不是失败）
设备没连 / 环境变量没设     → 环境问题，走第十节
第一次是 gap_level=first    → 没建基线，建完再试（还没到第二次）
```

**六轮真机测试里，绝大多数被当成「失败」的东西，在严格定义下都不是失败。**

### 第 1 次失败：读 reason，照表做

**不要改代码。** 先看工具说了什么：

```powershell
python scripts/send_v12.py 会话名 "内容"
# RESULT=FAIL reason=input_failed
```

| `reason` / 现象 | 意思 | 你该做的 |
|---|---|---|
| `input_failed` | 文字没进输入框 | 输入法不是 ADBKeyboard。检查 `adb shell ime list -s` |
| `no_input_box` | 找不到输入框 | 微信版本变了 → 先 `chain.py locate` 确认在聊天页 |
| `bad_chars` | 含半角 `<> & "` | 换全角，别用 `--force` |
| `no_such_chat` | 会话名不对 | `chain.py locate` 看真实列表 |
| `not_verified` | **走了流程但没确认发出** | 最危险。重进会话，看最后一条是不是你的 |
| `gap=real` 补不上 | 有真断层 | 先 `history.py --status`，看有没有基线 |
| `connected=false` | catchup 没接上 | 九成是没基线，跑 `history.py --import` |

**这一格能解决的问题，占实际的九成。**

### 第 2 次失败：熔断，禁止换方向

```
第 2 次失败 → 你被禁止做下面这件事：
               「这条路走不通，我换个思路实现它」
```

因为「换个思路」正是六次事故里每一次的开场。

**第 2 次失败时，唯一允许的动作是跑三个自检：**

```powershell
python scripts/check_env.py        # 环境对不对
python tests/test_overlap.py       # 合并逻辑对不对（21 个用例）
python tests/test_guards.py        # 「看起来成功」的防线（16 个用例）
python tests/check_manifest.py     # 工具有没有被动过
```

然后按结果分两路：

```
有红的  → 修红的那一项。修完重试。**不要进 inner/**。
          红的意思是「你手上的东西和文档不一致」，
          不是「这套工具缺功能」。

全绿    → 你的失败是真实的。
          → 现在才允许读 inner/闸门.md
```

**这两步的顺序不能反。** 先读文档再自检，你会带着「我要找理由改代码」的心态去自检，
然后把环境问题看成设计问题 —— 这正是前六轮的做法。

### 为什么一定要「先红后绿」

```
红着的时候改代码  =  在一个坏掉的基础上做实验
                   → 你不知道新代码好不好，因为旧的是坏的
                   → 修好一个又坏一个，最后谁也说不清

绿着的时候改代码  =  有一个可信的基线
                   → 改坏了立刻知道
```

`check_manifest.py` 会在你新写文件时报红，就是这个道理 ——
**它让「越界」变成一个能被发现的事件，而不是一个悄无声息的习惯。**

### 身份升级只有两条路

读 `inner/闸门.md` 之后，你仍然不是「开发者」。要变成开发者，必须满足：

**门 A：能力确实不存在**

```
AGENTS.md 的表里没有
AND inner/ 里也没有对应的坑
AND 两次失败 + 三个自检全绿
```

**门 B：现有的确实做错了**

```
两次失败 + 三个自检全绿
AND 你能指出具体哪一行代码导致了失败
AND 你能说明修它不会破坏已有的 21 个用例
```

```
「我觉得这样设计不好」不构成门 B。
必须是具体的、可复现的错误。
```

**改完记得退回操作者。** 开发者是一个临时状态，不是新身份 ——
改完不退回去的人，会开始给所有东西「顺手优化一下」。

---

## 十、环境问题怎么查

环境和用法是两回事。**环境不对时，任何工具都表现得像「缺功能」。**

```powershell
python scripts/check_env.py
```

它不碰手机，只检查 Python / adb / 序列号。输出是权威的。

| 症状 | 查这个 |
|---|---|
| `'python' is not recognized` | 用 `scripts\fish_env.cmd`，它会找 Python 并加进 PATH |
| `'adb' is not recognized` | 同上 —— `fish_env.cmd` 现在也把 platform-tools 加进 PATH 了（原来只设 `FISH_PHONE_ADB`，`adb ...` 裸命令仍然找不到） |
| `无法加载文件 ... 禁止运行脚本` | PowerShell 执行策略。用 `.cmd`，不要用 `.ps1` |
| `device ... not online` | `adb devices` 看序列号，和 `FISH_PHONE_SERIAL` 对不对 |
| 中文乱码 | `PYTHONIOENCODING=utf-8`，`fish_env.cmd` 会设 |
| 微信不在前台 | 先 `chain.py locate`，别在别的 App 上执行发送 |
| 连着 USB 但 adb 掉线 | 换线 / 换口，或 `adb kill-server && adb start-server` |
| 通知收不到 | `adb reverse tcp:18790 tcp:18790` 有没有做 |
| `frida.InvalidArgumentError: device not found` | **不是设备问题** —— frida 不会自己起 adb server。先 `adb start-server`。`fish_env.cmd` 和 `hook_final.py` 现在都会自动起 |

**平台限制**：

```
✅ Windows（已验证）
❌ macOS / Linux（路径用了反斜杠硬拼，未适配）
```

---

## 十一、诚实边界：这些事现在做不到

**这不是待办列表，是已知的事实。** 写在这里是为了让你不要以为「应该能做到」。

| 做不到 | 原因 | 现在的样子 |
|---|---|---|
| 批量发消息后确认漏没漏 | `send_burst` 只能做粗略尾部检测（连发期间变化测不准） | 发完单独调一次 `listen` |
| 连发期间对方说的话 | 发完回列表已恢复通知通道，但那十几秒里 UI 树没在读 | 靠发完的 `listen` 补齐 |
| 聊天期间靠通知知道对方插话 | 当前会话的通知会被撤回 | 靠 `send()` 的 `missing`；或用 `watch.py --peek` 查 o_u |
| 非文本消息的完整内容 | 只拿到类型标记 | 输出 `[图片]` `[表情]` |
| 跨设备验证 | 只在小米 8 上跑过 | 换设备要重新验 UI 特征 |
| 换 App 直接用 | `universal.py` 是空壳，**一个 App 都没配过** | 要按 `inner/01-看.md` 重新摸 |
| 熄屏时自动读消息 | dump 前要先亮屏 | 未自动化 |
| 感知层抽象 | `perception.py` 只有接口 | 不要以为它是可用组件 |
| `watch.py` 的端到端 | 手机→PC→落盘→叫醒已实测（2026-12-07）；但「微信真来消息时 SmsForwarder 会不会推」不在本仓库能测的范围 | 第一次用先 `watch.py --once` 手动确认 |
| hook 抓到的历史不完整 | `MSG_RE` 只认 `wxid_xxx:` 一种形状，实测 6541 个值只留下 30 条 | 基线只保证「有起点」，不保证完整（见假设 23） |
| 基线里认不出「我发的消息」 | hook 给的是 wxid，没有自己的标识 | `mine` 判断只能靠 `listen` 的屏幕位置（见假设 24） |
| 验证基线顺序对不对 | hook 产物**没有时间戳**，只能假设文件顺序是旧→新 | 导入后用 `history.py --status` 看尾部是不是最近的话 |

**这些边界写在这里，不是要你去补。** 是要你在遇到时认出它 ——
认出它是「已知的」，而不是「坏了」。

（真正的缺口清单和修复顺序在 `inner/闸门.md` 里，但**进去之前先过自检**。）

---

## 十二、报告问题的正确方式

仓库里有 6 轮真机测试记录（`inner/案例/test-reports/`）。如果你发现问题：

1. **先确认能不能复现** —— 一次出现可能是环境抖动
2. **记录完整命令和输出** —— 不要只说「报错了」
3. **对照 `inner/案例/被证伪的假设.md`** —— 可能这个坑已经记过了
4. **区分「我的用法错」和「仓库的问题」** —— 退出码 1 通常是前者

**如果你要报告「这个功能不存在」**，先回答这三个问题：

```
· 我在第三节的表里找过了吗？
· 我用文档里的用法试了两次吗？
· 三个自检全绿吗？
```

三个都是「是」，你的报告才有价值。否则先回去补这三步。

---

## 一句话

```
手机是眼睛和手，Windows 是脑。
所有判断在 Windows，所有动作走 adb。

最危险的不是报错，是看起来成功。
第二危险的，是「我觉得它在挡我」——
它挡你的时候，通常是你走错了。
```
