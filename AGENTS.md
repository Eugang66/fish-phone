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

17 个用例，全部来自真实踩坑。**必须 17/17。**

如果这里失败，说明你手上的代码有问题，不要继续。

---

## 三、能力清单：能做什么

| 能力 | 命令 | 需要什么 |
|---|---|---|
| 搜索会话 / 判断当前页面 | `python scripts/chain.py locate` | 设备 |
| 发消息 | `python scripts/send_v12.py <会话名> "<内容>"` | 设备 |
| 批量发 | `python -c "from send_burst import send_burst; send_burst(...)"` | 设备 |
| 读会话 | `python scripts/listen.py read <会话名>` | 设备 |
| 向上补读 | `python scripts/listen.py catchup <会话名>` | 设备 |
| 收通知 | `python scripts/notify/wechat_notify_server.py` | 无需设备（另开进程） |
| 读完整历史 | `python scripts/wechat_read/hook_final.py` | 设备 + frida，**会重启微信** |

### 发消息前必须知道

```powershell
# 第一次接通时，先用 dry 模式验流程，不真发
python scripts/send_v12.py <会话名> "内容" --dry
```

`--dry` 会走完整个流程但不点发送。**这是唯一安全的验证方式。**

### 退出码

| 脚本 | 0 | 1 | 2 |
|---|---|---|---|
| `check_env.py` | 全部就绪 | 有阻塞项 | — |
| `listen.py` | 成功 | 无参数 | 进不去会话 / 读不到 |
| `send_v12.py` | 成功 | 失败 | **（未实现）** |

⚠️ **`send_v12.py` 没有退出码 2。** 它把所有失败都归为 1，所以看到 1 时
需要看输出文本判断是「参数错」还是「环境问题」。这是已知缺陷，见
`docs/test-reports/` 中的记录。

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
UI 树只能读到可视区，实测 4-14 条（取决于消息高度）
超出部分必须向上滚动，否则读不到
```

**不要用「条数」判断是否漏读。** 正确的判据是 `before_count == after_count`
（发送前后条数相同 = 有一条被顶出去了）。

### 特殊字符

```
半角 < > & "  →  微信会静默转义成 &lt; 等，或让输入框变空
全角 ＜ ＞ ＆ ＂  →  正常
```

`check_input()` 已经拦截。**不要用 `force=True` 绕过**，除非你确认对方能接受乱码。

---

## 六、技能怎么用（重要）

`skills/` 下有 6 份 SKILL.md，是**渐进加载的判断依据**，不是文档。

### 如果你是 DSH

把 `skills/` 下每个目录复制到 `~/.dsh/skills/`，它们会自动被发现：

```powershell
Copy-Item -Recurse skills\* "$env:USERPROFILE\.dsh\skills\"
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
