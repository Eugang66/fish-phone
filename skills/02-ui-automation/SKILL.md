---
name: android-ui-automation
description: 在已 root 的 Android 手机上，用 UI 树驱动任意聊天/社交 App 的通用方法。包含 8 条跨 App 界面规律、通道选择、后置校验纪律，以及把一个新 App（如钉钉）摸清结构的探测清单。
whenToUse: 需要在一台手机上自动操作某个 App、给新 App 写驱动、或既有自动化开始「静默失败」时。
---

# Android UI 自动化 · 跨 App 通用规律

> 从微信、QQ 两个 App 的实测中提炼。**规律通用，具体 id 和数值必须重测。**
> 基线设备：小米 8（dipper）/ HyperOS / Android 13 / Magisk 30.7 / 1080×2248 @440dpi。

---

## 零、三条最贵的教训

```
1. 动作后必须校验    —— 只看返回码 = 假成功
2. 校验要看位置      —— 同一个文字在不同区域，含义相反
3. 测一个通道时，不要依赖另一个未验证的通道
```

**最危险的不是报错，是看起来成功。** `input tap` 在没有 root 的 shell 下会返回退出码 0，但什么也不做。脚本会一路「成功地失败」下去。

---

## 一、通道选择（本机实测耗时）

### 读界面

| 方法 | 耗时 | 结论 |
|---|---|---|
| `uiautomator2` 的 `dump_hierarchy()` | 380–900 ms | ✅ 默认 |
| u2 局部查询 `d(className=...)` | 344 ms | ✅ 只查一两个元素时 |
| `uiautomator dump` 命令 | **4153 ms** | ❌ 禁用，每次新起 Java 进程 |
| 复用同一次决策内的已解析 XML | ~44 ms | ✅ 必须这么做 |

**dump 是唯一的大头。** 减少 dump 次数是唯一有效的优化方向。

### 写操作

| 操作 | 通道 | 耗时 | 结论 |
|---|---|---|---|
| 点击 | root `su -c "input tap x y"` | 113 ms | ✅ 唯一可靠 |
| 点击 | u2 `.click()` | — | ❌ MIUI 拦 `INJECT_EVENTS` |
| 点击 | shell `input tap`（无 root） | 返回 0 | ❌ **静默失败** |
| 中文输入 | ADBKeyboard `ADB_INPUT_B64` 广播 | 115 ms | ✅ 不受长度影响 |
| ASCII 输入 | root `input text` | ~110 ms | ✅ |
| 清空输入框 | `ADB_CLEAR_TEXT` 广播 | 172 ms | ✅ 比逐字删除快 8 倍 |
| 清空（备选） | 逐字删除 ×10 | 1344 ms | ⚠️ |
| 按键 | root `input keyevent` | 112 ms | ✅ |

**中文输入必须用输入法广播。** `input text` 只吃 ASCII。
实测可用的只有 **ADBKeyboard**（`com.android.adbkeyboard/.AdbIME`）：

| 输入法 | 问题 |
|---|---|
| 微信输入法 `wetype` | 默认可能是「听写」子服务，注入进不去 |
| 百度输入法 | 无法从 shell 直接写入 |
| ADBKeyboard | 接收广播，中文可用；**emoji 会显示为 `..`** |

---

## 二、8 条跨 App 规律

### 规律一：每个页面有一套自己的 resource-id

微信实测，两套 id 完全不重叠：

```
会话列表   kbq(会话名)  ht5(预览)   otg(时间)   o_u(未读)
聊天页     brc(发送者)  bkl(消息)   br1(时间)   EditText
```

所以：**看 id 集合就知道在哪一页**，不用猜，也不怕中英文切换。

```python
PAGE_SIGNATURES = {
    'list': {'kbq', 'ht5', 'otg'},
    'chat': {'brc', 'bkl', 'br1'},
}
```

**进新 App 的第一件事，就是把每一页的 id 集合记下来。**

---

### 规律二：可点击的是容器，不是文字

```
kbq  View          clickable=False   bounds=(205,258,867,320)   ← 文字在这
父   LinearLayout  clickable=True    bounds=(0,220,1080,414)    ← 真正可点的
```

点文字中心 (536,289) → 没反应；点容器中心 (540,317) → 成功。

```python
def click_text(xml, text):
    node = find(text)
    if node.clickable:
        return tap(node.center)

    # 往上找可点击的祖先：包含该 y、宽度够大
    ancestors = [n for n in nodes
                 if n.clickable
                 and n.top <= node.top <= n.bottom
                 and n.width > screen_width * 0.4]

    # 取面积最小的那个（最贴近目标行，不会点到整个列表）
    return tap(min(ancestors, key=lambda n: n.area).center)
```

**为什么取面积最小**：可点击祖先有多层（行容器、列表容器、页面容器）。最小的是这一行，最大的是整个列表，点后者可能落到空白。

---

### 规律三：一行不是同一个 Y

```
kbq  y=258  '群聊A'               ← 会话名
otg  y=258  '晚上7:32'           ← 时间（同 Y）
ht5  y=326  '联系人A: [动画表情]'    ← 预览（差 68px）
```

按 Y 相等分组 → 预览会丢。正确做法是**按区间归属**：

```python
heads = sorted([(n.top, n.name) for n in kbq_nodes])
for i, (y, name) in enumerate(heads):
    next_y = heads[i+1].top if i+1 < len(heads) else INF
    attached = [n for n in others if y <= n.top < next_y]
```

核心：行有「头部主键」（会话名），其余元素靠 y 区间归属到它。

---

### 规律四：页面分类用组合特征，不用单一特征

```python
# ❌ 错
if 'EditText' in xml: return 'chat'

# ✅ 对
if has_edit and has_chat_ids:  return 'chat'
if not has_edit and has_list_ids: return 'list'
```

**为什么**：页面切换时 dump 可能拿到混合树（旧页 + 新页），某些页面本来就有 EditText（搜索页）。

特征要能互相排除，不能一个条件决定一切。

---

### 规律五：返回是链条，不是跳转

```
聊天页  →返回→  会话列表
会话列表 →返回→  通讯录
通讯录  →返回→  桌面
```

每次返回只退一级，而且：

- 返回后有**退出动画**
- 立刻 dump 拿到的是**过渡态**（旧树）
- 必须等界面稳定：**连续两次 dump 相同**

```python
def back_until(predicate, max_steps=4):
    for _ in range(max_steps):
        if predicate(classify(current())):
            return True
        key_back()
        wait_stable()      # ← 不能省，代价是至少 2 次 dump
    return False
```

---

### 规律六：单页缺的信息，从相邻页补

微信实例：

```
问题：聊天页标题是自绘 View，text=''，读不到会话名
方法：返回列表，聊天页的「最后一条消息」== 列表的「预览」
      找到预览匹配的那一行，就是会话名
```

通用形式：

```
页面 A 缺字段 X
  ↓ 返回
页面 B 有字段 X，且有能关联到 A 的字段 Y
  ↓
A 的 Y == B 的第 i 行 Y   →   X = B 第 i 行的 X
```

**能用条件**：A、B 有可关联字段；B 是 A 的直接上一级；关联字段在 B 里唯一。

---

### 规律七：进入时验证，结果时校验，中间不要反复验证

踩过的坑：为了确认「我在目标会话」，做成了

```
进会话 → 返回 → 比对 → 再进会话 → 输入 → 发送     ← 17 秒
```

正确：

```
进会话（点对了行）→ 确认有 EditText → 输入 → 发送 → 校验结果
```

- **进入时验证**：点之前确认点的是哪一行（一次）
- **结果校验**：发送后确认消息真的出现了（必须）
- **不需要**：进去后再返回验证一遍

判断标准：**验证是为了防止做错，不是为了证明做对了。**

---

### 规律八：区分「界面变化」和「页面变化」

```
聊天页 → 输入文字 → 发送按钮出现    （界面变了，页面没变）
聊天页 → 收到新消息 → 界面变了      （页面没变）
聊天页 → 按返回 → 页面变了
```

**判断页面是否切换，看页面 id 集合有没有变，不是看文字有没有变。**

---

## 三、五条铁律

```
1. 每次操作前先确认状态        状态错，后面全错
2. 动作后必须校验              不能只看返回码
3. 校验要看位置                不只是「存在」
4. 不要用未验证的通道去测另一个通道
5. 复用同一次 dump             一次决策内所有判断基于同一份 xml
```

第 5 条的含义：如果判断过程中又 dump 了一次，你看到的是不同时刻的世界，两个判断互相矛盾。

---

## 四、探测一个新 App 的清单

目标 App 换成钉钉、Telegram、飞书时，按这个顺序做，**只有「页面结构」需要重测，其他都能复用**。

```
□ 1. 启动 App，dump 首页
      → 记录带文字的 resource-id 集合

□ 2. 进入每种页面，各 dump 一次
      → 会话列表、聊天页、设置页、搜索页
      → 记录每页的 id 集合，找互不重叠的特征

□ 3. 在每个页面找目标元素
      → 会话名是什么 id
      → 输入框是什么 class（可能无 id，只能靠 class）
      → 发送按钮是文字还是图标
      → clickable 是 true 还是 false
      → 需要点父容器时，父容器的 id 和 bounds 规律

□ 4. 测试返回键
      → 记下返回链条（每次返回到哪一页）
      → 测「输入法开着时，第一次返回是否被吞」

□ 5. 找跨页关联字段
      → 列表的预览 ↔ 详情的内容
      → 用于反推单页缺的信息

□ 6. 测会话行解析方式
      → fields：会话名/预览/时间在独立节点
      → blob：拼在一个 content-desc 字符串里
      → 决定 row_parser 策略
```

### 实测耗时证明（经验可复用）

| App | 耗时 | 新坑数 |
|---|---|---|
| 微信（第一个） | 约 4 小时 | 13 个 |
| QQ（第二个） | **约 1 小时** | **0 个** |
| 第三个（预测） | 约 40 分钟 | 0–1 个 |

**差值就是经验复用的量化证据。**

### 什么该复用，什么该重测

```
✅ 直接复用（跨 App 甚至跨系统）：
   屏幕唤醒、dump 重连、输入法广播输入、root input tap、
   输入法吞返回键、按 y 区间分组行、校验要区分位置

❌ 必须重测：
   每一页的 resource-id、发送按钮是文字还是图标、
   是否有可用的标题字段、会话行的解析方式
```

---

## 五、性能基线（判断是否异常）

| 操作 | 正常范围 |
|---|---|
| dump 一次 | 380–900 ms（随界面复杂度上升）|
| tap | 110–140 ms |
| 广播输入 | 100–140 ms |
| `ADB_CLEAR_TEXT` | 80–170 ms |
| 单条发送（完整流程） | 5–9 秒 |
| 批量（会话保持，每条） | 1.4–1.6 秒 |

**远超这个范围说明设备在忙或出了问题，不要盲目重试。**

---

## 六、设备侧前提（一次配置）

```bash
# 1. 设备连接
adb devices                              # 应是 device 状态

# 2. root（本机实测：无 root 的 shell 点击静默失败）
adb shell su -c id                       # 应有 uid=0

# 3. 输入法必须是 ADBKeyboard
adb shell su -c "ime enable com.android.adbkeyboard/.AdbIME"
adb shell su -c "ime set com.android.adbkeyboard/.AdbIME"
adb shell settings get secure default_input_method

# 4. 屏幕亮着
adb shell dumpsys power | grep mWakefulness
```

**出问题时的排查顺序**（90% 在前三项）：

```
1. 设备连着吗？        adb devices
2. 屏幕亮着吗？        dumpsys power
3. 输入法对吗？        settings get secure
4. uiautomator 活着吗？ dump 是否报 RemoteDisconnected
5. 当前在哪一页？      跑一次 classify()
```
