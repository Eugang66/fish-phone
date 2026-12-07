# 鱼的手机

**把一台已 root 的 Android 手机，变成 AI 的眼睛和手。**

---

## 这是什么

一套**已经能用的工具**。不是示例，不是教程，不是「思路演示」。

```
发消息    可以，5-7 秒/条，43 次连发稳定
读消息    可以，可视区 4-9 条全文
补读      可以，向上滚动接回上一次读到的位置
收通知    可以，事件驱动，不轮询、不耗电
等新消息  可以，读本地文件叫醒你，不碰手机
读历史    可以，Frida hook 微信自己的查询，代价是重启微信
```

拿到手机、装好依赖，三条命令就能跑：

```powershell
python scripts/check_env.py               # 环境自检，先跑这个
python scripts/listen.py read 目标会话     # 读
python scripts/send_v12.py 目标会话 "内容" # 发
```

**AI 直接读 [AGENTS.md](AGENTS.md)。** 那一份是给它的操作手册——
有什么工具、按什么顺序调、失败了怎么办。本文是给人看的。

---

## 为什么值得看

工具本身不难抄。难的是那些**看起来能用、实际不能用**的地方：

| 你会先试的 | 实际必须做的 | 差异来源 |
|---|---|---|
| `accessibility.click()` | root `input tap` + 位置校验 | click 被 `INJECT_EVENTS` 拦 |
| 解密聊天数据库 | hook App 自己的 SQL 查询 | 密钥拿不到，版本一变就废 |
| 定时轮询 dump | 通知叫醒 | 轮询会闪屏、把未读抹掉 |
| 跨次比较 y 坐标 | 文本指纹 + 每次读取独立序号 | y 只在一次读取内有效 |

前两列都是「照着做就废」的坑。**这些坑有 29 条，都记在 [inner/案例/被证伪的假设.md](inner/案例/被证伪的假设.md) 里。**

---

## 三层结构

这个仓库按「谁在读」分层，不是按「代码/文档」分层：

```
surface    AGENTS.md        操作者（AI 的默认身份）
                            有什么工具、怎么调、失败怎么办

skills/    6 份判断依据      出了症状才读
                            只在上下文里留一行摘要

inner/     里层              维护者和开发者才进
                            为什么这么设计、错在哪儿、六轮测试记录
                            操作者不需要读，读了也不会变强
```

`inner/` 只有在你要**改造这套工具**、或者**用它开发下一个 App** 时才需要。
日常用它干活，永远不用进去——`AGENTS.md` 末尾写明了什么时候允许进。

---

## 这个项目是什么

```
手机是眼睛和手，Windows 是脑。
计算 / 模型 / 记忆全在本地 Windows。
连接只走 adb。
```

一部已经 root 的小米 8，被改造成一个 AI 可以操作的身体：
能发消息、能读消息、能发现自己在漏消息。

---

## 能做什么（v0.1.0 实际能力）

### 发消息（微信完整，QQ 部分验证）

```python
import sys
sys.path.insert(0, 'scripts')
import send_v12

r = send_v12.send('目标会话', '内容', return_info=True)
# r['sent']      发送成功没有
# r['missing']   打字期间被顶出去的消息（精确到内容）
# r['gap']       missing 非空
```

**实测**：5-7 秒/条，43 次连续发送稳定。

### 读消息

```python
import listen

r = listen.listen('目标会话')
# r['gap_level']  'none' / 'first' / 'self' / 'real'
# r['messages']   读到的文本
# r['overlap']    和上次重叠几条
```

### 补读更早的消息

```python
listen.catchup('目标会话', stop_at=r['missing'])
```

### 收通知（独立进程）

```powershell
python scripts/notify/wechat_notify_server.py
```

手机端 SmsForwarder 抓微信通知，HTTP POST 到本机，存成 JSONL。

### 读完整历史（Frida，最后手段）

```powershell
python scripts/wechat_read/hook_final.py
```

**代价**：必须重启微信，90 秒 + 对话中断。

---

## 三条命令跑起来

**前提**：手机已 root，装了 ADBKeyboard，微信已登录。

```powershell
# 1. 听（第一次先跑自检，它会告诉你缺什么）
python scripts/check_env.py

# 2. 听
python scripts/listen.py read 目标会话      # 「目标会话」换成真实的会话名

# 3. 说
python scripts/send_v12.py 目标会话 "内容"

# 4. 补
python scripts/listen.py catchup 目标会话
```

**注意**：命令里的 `目标会话` 是**占位符**，要换成你实际的会话名
（比如 `文件传输助手`）。不换会报「找不到会话」。

**想先验证逻辑对不对（不需要手机）**：

```powershell
python tests/test_overlap.py
# 21 个用例，全部来自真实踩坑
```

---

## 依赖

```powershell
python -m pip install uiautomator2
```

只需要这一个。`adb` 是外部工具，不在 pip 里——
装 Android Platform Tools，或者设 `FISH_PHONE_ADB` 指向它。

**其他都是标准库**，不用装。

---

## 成功长什么样

`listen.py read` 的输出：

```
=== 文件传输助手 ===
  读到 7 条:
    '这是一条测试消息'
    '第二条'
    ...
  进会话前 o_u: 3
  重叠: 6 条（down）✅ 连续
        合并后共 13 条
```

**怎么判断真的成功了**：

| 看到什么 | 含义 |
|---|---|
| `重叠: N 条（down）✅ 连续` | 正常，读到新消息了 |
| `重叠: — （首次读取）` | 首次，没有可比对象，也正常 |
| `重叠: 0 ❌ 真断层` | 中间可能漏了，考虑 `catchup` |
| `读到 0 条` | 会话选错了（比如「公众号」这类没有消息节点） |

`send_v12.py` 的输出：

```
✅ 已发送 总耗时 5757 ms
```

**退出码**：`0` 成功 / `1` 用法错 / `2` 运行失败。
AI 判断成败请**先看退出码**，它比输出文本可靠。

**只有出现 `✅ 已发送` 才是真的发出去了。**
「没报错」不等于「发出去了」——这是这个项目最重要的教训之一。

---

## 配置

源码里没有硬编码任何设备信息。两个环境变量：

```powershell
# 设备序列号，`adb devices` 第一列。
$env:FISH_PHONE_SERIAL = '你的设备序列号'

# adb 路径。不设会自动找常见位置，再找 PATH。
$env:FISH_PHONE_ADB = 'C:\platform-tools\adb.exe'
```

**为什么不用硬编码**：写死序列号有两个问题——别人跑不起来，而且序列号不该公开。

---

## 适用范围

### 用于

- 在**自己的设备**上，操作**自己的账号**
- 研究 Android UI 自动化的可行性与边界
- 学习移动端数据提取（Frida hook）的工程方法
- 参考「哪些路走不通、为什么」的实测记录

### 不用于

- 批量注册、群发、营销、刷量
- 操作他人账号，或读取他人数据
- 绕过平台风控、反作弊、安全机制
- 任何违反平台用户协议的商业用途

### 关于风险

本项目采用**屏幕模拟点击 + 虚拟键盘注入**，与真人操作在系统层面无差别，
不修改目标应用、不注入恶意代码、不绕过任何安全机制。

但请注意：

- 自动化操作可能违反平台的用户协议，**账号风险由使用者承担**
- 读取聊天记录涉及个人隐私，**仅限自己的数据**
- root 操作有变砖风险，见 `skills/01-phone-hardening/`

**代码是公开的、可审计的。用它做什么，取决于使用者。**

---

## 已知限制（诚实版）

这些不是 bug，是**物理约束**，每一条都有实测数据。

| 限制 | 数值 | 原因 |
|---|---|---|
| 只能读到可视区 | **4-9 条** | RecyclerView 回收，滚出屏幕的节点不在 UI 树里 |
| 发送期间盲区 | **5-8 秒** | 发占着前台，收的两条通道都失效 |
| 读一条耗时 | 1.75 秒 | 含进出会话 |
| 补拉一条 | 1.2 秒 / 4-5 条 | 滚动渲染 |
| Frida 读全部 | 90 秒 + 重启 | 主进程反调试，只能 spawn |

**4-9 条的出处**：`inner/案例/test-reports/TEST_ROUND2.md` 的实测表（读到 4/6/7/9 条），以及 `skills/04-wechat-listen` 里的节点统计（节点总数 184，屏幕外节点 0）。
条数会浮动是因为每条消息高度不同（长消息占多行）。

**还有一条**：半角 `< > & "` 会被微信静默转义（全角不会）。
`send()` 已加前置拦截，但这是微信的行为，我们改不了。

---

## 目录结构

```
fish-phone/
├── README.md
├── LICENSE
├── .gitignore
│
├── skills/               给 AI 读的判断依据（6 份）
│   ├── 01-phone-hardening/     前置准备：root、省电、身份统一
│   ├── 02-ui-automation/       跨 App 的 UI 树驱动通用方法
│   ├── 03-wechat-automation/   发消息（14 个坑）
│   ├── 04-wechat-listen/       读消息 + 补拉（15 个坑）
│   ├── 05-wechat-history/      Frida 读库
│   └── 06-wechat-notify/       通知转发
│
├── scripts/              可跑的代码
│   ├── MANIFEST.txt            工具清单：应该存在哪些 .py（自检的答案）
│   ├── check_env.py            环境自检（第一个跑这个）
│   ├── history.py              建基线：把完整历史灌成初始锚点
│   ├── send_v12.py             发消息（最成熟）
│   ├── listen.py               聆听 + 补拉
│   ├── overlap.py              重叠检测（纯函数，可单测）
│   ├── watch.py                等：读本地通知文件叫醒你，不碰手机
│   ├── notify/                 通知服务
│   ├── wechat_read/            Frida 读记录
│   ├── wechat_pc/              PC 端尝试（失败的，留作经验）
│   └── qq/                     QQ（部分验证）
│
├── inner/                 里层：为什么这么设计、错在哪儿（维护者/开发者读）
│   ├── 闸门.md             ← 先读这个：什么时候允许进 inner/
│   ├── 01-看.md            新 App 怎么摸清页面结构
│   ├── 02-点.md            点击为什么必须 root + 后置校验
│   ├── 03-读.md            为什么 hook 而不是解密
│   ├── 04-等.md            为什么通知而不是轮询
│   ├── 05-补.md            为什么指纹而不是 y 坐标
│   └── 案例/               ← 证据，不是待办
│       ├── 被证伪的假设.md      29 条「我以为 X，实测是 Y」
│       ├── 原理.md
│       ├── FORM_FACTOR.md
│       ├── FISH_PHONE.md
│       ├── PROGRESS.md
│       ├── FRIDA_MOBILE_GUIDE.md
│       └── test-reports/        六轮真机测试记录
│
└── tests/                自检（不需要设备）
    ├── test_overlap.py   21 个用例，对应 21 个真实踩过的坑
    ├── check_docs.py     文档里引用的路径、数字、脚本是否真实存在
    └── check_manifest.py scripts/ 下有没有被偷偷加/删文件
```

---

## 阅读顺序

**如果你是想用的 AI**：

```
1. AGENTS.md                                 全部。这是操作手册
2. skills/01-phone-hardening/                环境不对时
3. skills/03-wechat-automation/              发消息出症状时
4. skills/04-wechat-listen/                  读消息出症状时
```

**到这里就够了。** 不要主动进 `inner/`。

**如果你要改造这套工具，或者用它开发下一个 App**：

```
1. inner/闸门.md                        ← 先确认你有资格进
2. 按你的问题挑一份：
   inner/01-看.md        位置怎么判断
   inner/02-点.md        点击为什么必须 root + 后置校验
   inner/03-读.md        为什么 hook 而不是解密
   inner/04-等.md        为什么通知而不是轮询
   inner/05-补.md        为什么文本指纹而不是 y 坐标
3. inner/案例/被证伪的假设.md            29 条「我以为 X，实测是 Y」
4. inner/案例/原理.md                   整体设计为什么长这样
```

**别通读那五份。** 通读会让你产生「我理解了所以要重写」的错觉，
而那正是六次事故的共同前奏。挑和你问题相关的那一份。

`inner/案例/` 下是六轮真机测试和一轮失败的 PC 端尝试，都是当时的事实记录，
不再修改。它们是证据，不是待办。

---

## 适用环境

```
设备    小米 8（dipper）
系统    Android 13 / HyperOS
Root    Magisk 30.7
微信    8.0.80
输入法  ADBKeyboard（必须）
```

**微信版本敏感**：UI 元素的 resource-id 每版可能变。
换版本后先跑 `scripts/chain.py locate` 确认。

---

## 真机测试记录

每一轮都是真实操作后记录，不是构造数据。

| 轮次 | 主题 | 主要发现 |
|---|---|---|
| 1 | 只看列表预览 | 列表预览就是最好的收件箱 |
| 2 | 进会话读 | `o_u` 不可靠；gap 需要分级 |
| 3 | 持续聊天 43 次 | 状态膨胀；`before == after` 是丢失判据 |
| 4 | 长跑 | 补拉造成镜像重复 |
| 5 | 压力测试 | 跨次用 y 坐标判断必失效 |
| 6 | 特殊字符 | 半角被转义，全角不会 |

完整报告在 `inner/案例/test-reports/`。

---

## 许可

MIT。随便用，出事别找我。

---

## 一句话

```
手机是眼睛和手，Windows 是脑。
所有判断在 Windows，所有动作走 adb。
能用脚本就别做插件 —— 插件只是四种形态之一，不是唯一。
```
