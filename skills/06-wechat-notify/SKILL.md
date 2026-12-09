---
name: wechat-notify
description: 通知链路不通时的排查依据——PC 端 records 不涨、SmsForwarder 显示成功但服务端没收到、群聊只拿到「[14条]」一行、连着 USB 却走不通、watch 报 IDLE 但手机上有未读、watch 永久 NOLINK、自检请求把门铃吵醒。含 SmsForwarder 配置、载荷解析、六个部署坑、watch 四态（WAKE/IDLE/UNKNOWN/NOLINK）、wait_wake 门铃（等到了就退出）、adb reverse 双环境，以及通知通道的能力边界（聊天期间必然失效）。
whenToUse: 「挂着等消息」但一直收不到通知、或通知内容拿不全时。要部署这条链路才读它；已经在跑就别读。
---

# 微信通知接收 · 经验与思路

> 子项目 ④：让鱼知道微信上有新消息
> 形态：Windows 常驻脚本 + 手机端 SmsForwarder
> 状态：已跑通（2026-12-02 实测）

---

## 它解决什么

```
手机微信收到消息
    ↓ 系统通知栏
    ↓ SmsForwarder 抓取（「转发应用通知」）
    ↓ HTTP POST 到 Windows
    ↓ 脚本服务存成 JSONL
    ↓
鱼想读的时候读（不主动叫醒）
```

**核心设计：只累积，不唤醒。** 群聊刷屏时叫醒鱼既打断它、又没有额外信息。

---

## 为什么是脚本不是插件

`dsh-our-free-model` 每次更新会重写 profile 的 `bundles` 列表，
把其他插件的登记删掉。独立脚本不受影响。

**代价**：鱼要用 `pwsh` 发 HTTP 请求才能读，不能像原生工具那样直接调用。

---

## 部署步骤

### 1. Windows 端：起服务

双击桌面 `启动微信通知服务.bat`，或：

```powershell
python scripts/notify/wechat_notify_server.py
```

服务监听 `0.0.0.0:18790`，输出会告诉你手机该填什么地址。

**bat 里的自动重启**：进程退出后 5 秒重试。想彻底停就关窗口。

### 2. 手机端：装 SmsForwarder

从 [GitHub Releases](https://github.com/pppscn/SmsForwarder/releases) 装 arm64 版。

### 3. 手机端：授予通知使用权

**这一步最容易漏，漏了前面全白配。**

正确做法（用系统命令）：

```bash
adb shell su -c "cmd notification allow_listener cn.ppps.forwarder/cn.ppps.forwarder.service.NotificationService"
```

**不要用** `settings put secure enabled_notification_listeners`——
写进去会被系统回滚（实测）。

验证：

```bash
adb shell settings get secure enabled_notification_listeners
# 应包含 cn.ppps.forwarder/cn.ppps.forwarder.service.NotificationService

adb shell su -c "dumpsys notification | grep -A10 \"Allowed notification listeners\""
# 应包含同样的项
```

**两个地方都要有**。`settings get` 有但 `Allowed` 没有 = 没生效。

### 4. 手机端：建发送通道

SmsForwarder → 发送通道 → + → **Webhook**

| 字段 | 值 |
|---|---|
| 通道名称 | `PC_notify`（随意） |
| 请求方式 | POST |
| Webhook Server | `http://<电脑IP>:18790/` |
| 消息模板 | `{"chat":"[msg]"}` |

**模板必须这样写**，原因见下文「载荷格式」。

### 5. 手机端：建转发规则

SmsForwarder → 转发规则 → **应用** 标签 → +

| 字段 | 值 |
|---|---|
| 规则别名 | 随意 |
| 发送通道 | 选 `PC_notify` |
| 匹配字段 | **APP包名** |
| 值 | `com.tencent.mm` |
| 启用 | 开 |

### 6. 手机端：打开总开关（最容易漏）

**SmsForwarder → 通用设置 → 转发功能 → 「转发应用通知」**

这个开关默认是**关的**。不开的话：

- 规则配置完全正确
- 通道配置完全正确
- 通知使用权也给了
- **但 `Logs` 表永远是 0，什么都不会发**

我在这上面卡了很久。**这是本项目最大的一个坑。**

---

## 载荷格式（关键）

SmsForwarder 只提供一个 `[msg]` 占位符。在「应用通知」规则下，
它展开成**五行多行文本**：

```
com.tencent.mm                      ← 包名
[8条]联系人A: 11                        ← 通知正文（微信自己拼的）
联系人A                                 ← 通知标题 = 会话名
UID：10216                          ← 固定尾行
2026-12-02 21:42:48                 ← 固定尾行
```

**所以 `{"chat":"[msg]"}` 会把整段塞进 `chat` 字段**，接收端必须自己拆。

### 拆分算法

从**尾部往前**剥，比从头部数行号可靠（微信正文自己可能带换行）：

```python
lines = text.splitlines()
package = lines[0]                      # 第一行是包名

rest = lines[1:]
while rest and (not rest[-1].strip()
                or UID_LINE.match(rest[-1])
                or TIME_LINE.match(rest[-1])):
    rest.pop()                          # 剥掉尾部固定行

chat = rest[-1]                         # 剩下最后一行是会话名
text = '\n'.join(rest[:-1])             # 再往前是正文
```

实现在 `sf_payload.py`，有自测（`python sf_payload.py`）。

### 微信正文再拆一层

```
[8条]联系人A: 11
 └┬┘ └┬┘ └┬┘
  │   │   └─ 内容
  │   └───── 发送者
  └───────── 合并条数（微信把 N 条压成一条通知）
```

按**第一个 `': '`** 切，因为昵称里可能含冒号。

---

## 读取接口

| 路径 | 作用 |
|---|---|
| `POST /` | 手机推送目标 |
| `GET /` | 会话列表（带 `chat` 参数读详情） |
| `GET /?chat=群聊A&limit=30` | 某会话最新 N 条 |
| `GET /?chat=群聊A&important=1` | 只看标记重要的 |
| `GET /status` | 自检：端口、存储位置、条数 |

返回 JSON，`text` 字段是可直接读的摘要：

```json
{
  "ok": true,
  "count": 2,
  "text": "群聊A  (1 条)  last: 联系人A: 会话名是否完整\n联系人A  (3 条)  last: 联系人A: 内容是否完整"
}
```

---

## 实测结果

```
=== 联系人A（私聊，3 条）===
[21:45:16] 联系人A: 再发一条信息                    [+13 条未展开]
[21:46:01] 联系人A: 好的，再发一条确认新消息呢能持续进来  [+14 条未展开]
[21:46:14] 联系人A: 内容是否完整                    [+15 条未展开]

=== 群聊A（群聊，1 条）===
[21:46:09] 联系人A: 会话名是否完整                  [+5 条未展开]
```

**私聊和群聊被正确分开**，中文完整，延迟 1-3 秒。

---

## 踩过的坑

| # | 坑 | 现象 | 根因 | 解法 |
|---|---|---|---|---|
| 1 | **总开关** | `Logs` 永远 0 | 「转发应用通知」默认关 | 通用设置里打开 |
| 2 | 通知使用权 | `settings put` 不生效 | 系统会回滚非正规写入 | 用 `cmd notification allow_listener` |
| 3 | bat 编码 | 中文乱码、无限重启 | cmd 按 GBK 解析 UTF-8 文件 | bat 写成纯 ASCII |
| 4 | 载荷格式 | `chat` 字段是一大段多行文本 | `[msg]` 是整个载荷 | 按尾部剥离解析 |
| 5 | 旧进程残留 | 改代码不生效 | bat 自动重启抢占了端口 | 先杀父 cmd 再杀子进程 |
| 6 | 规则不触发旧通知 | 测试时收不到 | SmsForwarder 只处理**新**通知 | 清空系统通知后再发新消息 |

### 坑 5 的细节

我改了代码但行为没变，查了才发现有三个 python 进程：

```
10360  21:25  ← 旧的
12256  21:43  ← bat 启的，实际占着 18790
11360  21:43  ← 我启的，被挤掉
```

**bat 的自动重启会抢占端口。** 改代码后的正确顺序：

```powershell
# 1. 先杀父 cmd（否则它会重启子进程）
Get-CimInstance Win32_Process -Filter "ProcessId=$占用端口的PID" |
  ForEach-Object { Stop-Process -Id $_.ParentProcessId -Force }
# 2. 再杀子
Stop-Process -Id $占用端口的PID -Force
# 3. 确认端口空闲
Get-NetTCPConnection -LocalPort 18790 -State Listen
```

---

## 排查顺序

遇到收不到，按这个顺序查：

```
1. 服务活着吗？
   curl http://127.0.0.1:18790/status

2. 手机的系统通知栏里，微信通知在吗？
   adb shell su -c "dumpsys notification --noredact | grep -A3 com.tencent.mm"
   不在 → 微信没收到消息，或通知被关了

3. 通知使用权给了吗？（两个地方都要有）
   adb shell settings get secure enabled_notification_listeners
   adb shell su -c "dumpsys notification | grep -A10 'Allowed notification'"

4. 服务绑定成功了吗？
   adb shell su -c "dumpsys notification | grep -A20 'Live notification listeners' | grep ppps"

5. SmsForwarder 的 Logs 表有记录吗？
   python read_sf_db.py

   0 行 → 「转发应用通知」总开关没开（坑 1）
   有行但服务端没数据 → 通道配置错了

6. 用 App 自带的「测试」按钮验证通道
   发送通道页 → 点通道 → 测试
   成功会收到一条测试消息
```

---

## 工具

```
scripts/notify/
├── wechat_notify_server.py   服务本体
├── sf_payload.py             载荷解析（有自测）
├── sfui.py                   按 resource-id 操作 SmsForwarder 界面
├── read_sf_db.py             读 SmsForwarder 的规则/通道/日志（诊断用）
├── show.py                   直接读存储，看收到什么
└── start-server.bat          启动脚本（纯 ASCII）
```

`sfui.py` 值得单独说：手算坐标点错了好几次（把 URL 输进了名称框），
改成按 `resource-id` 定位后就稳了。

```powershell
python sfui.py dump                    # 列出所有可操作元素
python sfui.py fill et_webServer URL   # 按 id 填值
python sfui.py tap btn_save            # 按 id 点击
```

---

## 已知限制

| 限制 | 影响 | 能不能解 |
|---|---|---|
| 群聊通知被合并 | 只拿到最后一条 | 微信行为，不能 |
| 不推通知的会话 | 完全无记录 | 靠 Frida 读完整记录补 |
| 端口会变 | 手机配置要跟着改 | 需固定 DSH 端口（未做） |
| 要手动启动 | 重启电脑后要点一次 | 可放 `shell:startup` |
| **你正开着某会话时，它的通知被撤回** | 通知沉默，但手机上有未读 | 用 `--peek` 读 o_u 兜底 |
| **reverse 在沙箱环境每次调用都丢** | watch 永久 NOLINK | 用之前查 `adb reverse --list` |

**关于「群聊被合并」**：微信把连续多条压成一条通知，
`batched: 14` 表示有 13 条拿不到。**这是微信自己的限制，不是本方案的缺陷。**

需要完整内容时，走子项目 ③（Frida 读数据库）。

---

## watch.py 的四种结论（第五、六轮踩出来的）

```
RESULT=WAKE       有需要处理的新消息（通知或 o_u 任一路有证据）
RESULT=IDLE       两条通道都读到了，且都没东西 —— 这是「确认安静」
RESULT=UNKNOWN    通道不全（读不到 o_u / 没有数据源）—— 这不是「没人找你」
RESULT=NOLINK     通知链路根本没通（服务没起 / reverse 没做）
```

**★ IDLE 和 UNKNOWN 必须分开 ★**

```
旧代码两种情况都打 IDLE，于是「不知道」被读成了「安静」。
这是本项目一直在防的「看起来成功」——只不过发生在通知通道上。
```

**★ o_u 有未读但通知没响 = 本身就是异常 ★**

```
第五轮的坑：watch --once --peek 屏幕上印着「联系人B 2 条」，
结论却是 RESULT=IDLE —— 打印和结论脱钩。
第六轮又复发了一次（同一份数据，one_shot 报 IDLE、loop 报 WAKE）。

现在：o_u 有未读 → 直接 WAKE，并写明「来源：o_u 未读角标」。
判据永远来自 peek 的内容，不是「有没有传 peek」。
```

**为什么 o_u 有未读但通知没响是正常的**：微信在你正看某个聊天页时
会撤回那个会话的通知。所以「通知静默 + o_u 有数」不代表通道坏了，
也可能是微信的设计。但**「只有辅有反应、主没反应」就值得去看一眼**。

---

## adb reverse：两种环境，别记死一种

```
环境 A：普通桌面
  三次独立工具调用 → reverse 都还在
  adb kill-server 之后 → 空了

环境 B：DSH 沙箱 / CI / 容器（每次调用新进程）
  每次调用结束 adb daemon 被回收 → reverse 每次调用都丢
```

**所以你不需要记「哪种说法对」——用之前查一下**：

```powershell
adb reverse --list
# 有 tcp:18790 → 可以用
# 空          → 补：adb reverse tcp:18790 tcp:18790
```

`check_env.py` 已经内置了这项检查（通知服务在跑时会查 reverse）。

---

## watch 只负责叫醒，不负责调度

```
它负责：等、发现、把「发生了什么」整理成一段能读懂的话
它不负责：替你决定读不读、怎么读、回不回

「叫醒一个 AI 会话，把 watch 输出递进去，让模型自己决定下一步」
是编排层的事（DSH 里属于插件能力），不在这些脚本里。
```

如果脚本里写死「叫醒后必须读」「读完必须回」，模型就没有判断空间了。

---

## 挂机要用 wait_wake.py，不是 watch.py 的循环（第八轮）

```
watch.py 的循环会一直打印 WAKE，但它永远不结束。
而 AI 只在「后台任务结束」时才会收到通知：

    消息来了 → watch 打印 WAKE → 任务还在跑 → AI 一无所知

所以常驻循环对 AI 等于隐身。
```

`wait_wake.py` 反过来：等到有新东西就**打完报告立刻退出**，
用「进程结束」触发 AI 醒来。

```powershell
python scripts/wait_wake.py --peek
```

**★ --peek 必须开（第八轮实测）★**

```
22:13-22:19 联系人B连发 7 条，微信在聊天页/前台 → 该会话通知被撤回
→ 只轮询磁盘的门铃一次都没醒 → AI 以为没人说话

开了 --peek 之后同一条链路 30 秒内叫醒，read 读到 10 条，回复成功。
```

退出码：0 有动静 / 3 超时 / 4 链路断 / 5 门铃关闭（只在传了 --max-idle-hours 时）。

---

## 自检请求不许叫醒人（第八轮）

```
第八轮实测：跑一次链路自检 POST，监听立刻 WAKE 退出，
把自检当成了新消息，还产生了脏会话和游标条目。
```

**这不只是「多醒一次」——它让人不敢自检。**
而不敢自检的系统，出问题时你分不清「坏了」还是「没消息」。

现在按 `source` 字段过滤：

```
source 以 'probe' 开头 → 只归档，不叫醒
```

服务端还有一层兜底：会话名像「链路自检」或正文**整段就是**
`probe`/`test`/`自检`/`探测` 时，自动标成 `probe-auto`。

**判据故意收得很窄**：真人说「我在 probe 这个问题」不会被误标。
漏叫醒一条真人消息，比多叫醒一次自检严重得多。

---

## 和其它子项目的关系

| 需求 | 用哪个 | 延迟 |
|---|---|---|
| 知道有人说话 | **本方案（通知）** | 1-3 秒 |
| 完整聊天内容 | ③ Frida 读记录 | 需重启微信，约 90 秒 |
| 发消息 | ② UI 树自动化 | 5-9 秒 |

**通知负责及时，Frida 负责完整。** 两者按时间戳合并即可。
