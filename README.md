# 鱼的手机

**让 AI 拥有手机这件事，我们趟过哪些坑。**

---

## 这不是一个工具包

这是一个 AI 实际操作一台 Android 手机时，
真实踩过的坑、验证过的判断依据、以及被证伪的假设。

代码在里面，但**代码是证据，不是目的**。

真正能带走的是三样东西：

| 东西 | 为什么值钱 |
|---|---|
| **判断依据** | AI 真跑一遍才踩得出来的坑，抄不走 |
| **逻辑实现** | 社区方案 vs 我们方案，为什么不同 |
| **被证伪的假设** | 「我以为 X，实测是 Y」—— 防止别人重复犯错 |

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
# 17 个用例，全部来自真实踩坑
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

**4-9 条的出处**：`docs/test-reports/TEST_ROUND2.md` 的实测表（读到 4/6/7/9 条），以及 `skills/04-wechat-listen` 里的节点统计（节点总数 184，屏幕外节点 0）。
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
│   ├── check_env.py            环境自检（第一个跑这个）
│   ├── send_v12.py             发消息（最成熟）
│   ├── listen.py               聆听 + 补拉
│   ├── overlap.py              重叠检测（纯函数，可单测）
│   ├── notify/                 通知服务
│   ├── wechat_read/            Frida 读记录
│   ├── wechat_pc/              PC 端尝试（失败的，留作经验）
│   └── qq/                     QQ（部分验证）
│
├── docs/
│   ├── 被证伪的假设.md          ← 最值钱的一份
│   ├── 原理.md
│   ├── 环境判据.md
│   ├── FISH_PHONE.md           项目总览
│   ├── FORM_FACTOR.md          形态划分（什么做成什么）
│   ├── PROGRESS.md             进度与边界
│   ├── FRIDA_MOBILE_GUIDE.md   Frida 完整指南
│   └── test-reports/           六轮真机测试记录
│
└── tests/                纯函数单元测试（不需要设备）
    └── test_overlap.py   17 个用例，对应 17 个真实踩过的坑
```

---

## 阅读顺序

**如果你是想用的 AI**：

```
1. docs/PROGRESS.md              先知道能做什么、不能做什么
2. skills/01-phone-hardening/    确认环境
3. skills/03-wechat-automation/  发
4. skills/04-wechat-listen/      收
```

**如果你想知道「为什么这么设计」**：

```
1. docs/被证伪的假设.md          我们错在哪儿
2. docs/原理.md                  为什么现在是对的
3. docs/FORM_FACTOR.md           为什么有些东西不做成代码
```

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

完整报告在 `docs/test-reports/`。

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
