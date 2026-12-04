# QQ 页面结构 · 实测记录

> 2026-11-28 · 小米8（dipper / HyperOS / Android 13 / Magisk 30.7）
> QQ 版本见 `dumpsys package com.tencent.mobileqq | grep versionName`

---

## 一、核心 id 表

### 会话列表（`qq_list`）

| id | 元素 | 类型 | 说明 |
|---|---|---|---|
| **`aua`** | 会话行 | RelativeLayout | **clickable=True**，content-desc 含全部信息 |
| `kbi` | 底部 tab | TextView | 消息/频道/联系人/动态，y≈2147 |
| `z9v` | 搜索框 | ViewGroup | y≈226 |
| `ba1` | 账户及设置 | Button | |
| `ba3` | 快捷入口 | ImageView | |

### 聊天页（`qq_chat`）

| id | 元素 | 类型 | 说明 |
|---|---|---|---|
| **`input`** | 输入框 | EditText | bounds≈(43, 1957, 811, 2070) |
| **`send_btn`** | 发送按钮 | Button | 文字「发送」，clickable=True |
| **`371`** | **会话名** | TextView | **标题栏，可直接读！** |
| `36z` | 成员数 | TextView | 形如 `'(4)'` |
| `ivTitleBtnLeft` | 返回 | TextView | 文字「返回消息」 |
| `12z` | 聊天设置 | ImageView | |
| **`mjq`** | 消息发送者 | TextView | 每条消息上方的昵称 |
| **`mjn`** | 消息内容 | TextView | 消息正文 |
| `mkj` | 表情消息 | ImageView | content-desc 形如 `'表情[动画表情]'` |
| `dmj` | 输入区容器 | ViewGroup | y≈1941 |

---

## 二、和微信的完整对照

| 元素 | 微信 | QQ |
|---|---|---|
| 会话行 | `kbq` (View, clickable=False) | **`aua` (RelativeLayout, clickable=True)** |
| 会话名 | `kbq.text` | `aua.content-desc` 拆分，或聊天页 `371` |
| 预览 | `ht5.text` | `aua.content-desc` 拆分 |
| 时间 | `otg.text` | `aua.content-desc` 拆分 |
| 消息发送者 | `brc` | `mjq` |
| 消息内容 | `bkl` | `mjn` |
| 输入框 | `EditText`（无 id） | **`input`** |
| 发送按钮 | 无 id，靠 `text='发送'` | **`send_btn`** |
| 聊天页标题 | **自绘，读不到** | **`371`，能读** |
| 返回按钮 | 无 id | `ivTitleBtnLeft` |
| 底部 tab | 「通讯录/发现/我」 | `kbi`（消息/频道/联系人/动态） |

---

## 三、会话行的 content-desc 格式

这是 QQ 最关键的结构差异。**一行会话的全部信息在一个字符串里**：

```
'群聊A, ,成员辛: [动画表情],11/17'
 │      │  │              │
 │      │  │              └─ 时间
 │      │  └─ 预览（含发送者昵称）
 │      └─ 分隔符（两个逗号中间空）
 └─ 会话名
```

**其他实例**：

```
'<会话A>, ,<消息预览A>,晚上8:25'
'<会话B>, ,<消息预览B>,下午3:26'
'<会话C>, ,<成员庚>: <消息预览C>,消息免打扰'
```

注意最后一条：**时间位置可能是「消息免打扰」这种状态文字**，不是时间。

### 解析策略

```python
parts = blob.split(', ,')       # 用 ', ,' 分割，不是 ','
name = parts[0].strip()
rest = ', ,'.join(parts[1:])     # 剩余部分

# 时间在最后一个逗号后
m = re.match(r'^(.*),([^,]+)$', rest)
if m:
    preview = m.group(1).strip()
    stamp = m.group(2).strip()
```

**为什么不能简单 `split(',')`**：预览里可能有逗号（如 `'添加关联账号，同时接收多个账号消息。'` 里是全角逗号，但半角也可能出现）。

---

## 四、页面分类

```python
def classify(xml):
    if 'com.tencent.mobileqq:id/' not in xml:
        return 'not_qq'
    if 'com.tencent.mobileqq:id/input' in xml:
        return 'qq_chat'
    if 'com.tencent.mobileqq:id/aua' in xml:
        return 'qq_list'
    if 'com.tencent.mobileqq:id/kbi' in xml:
        return 'qq_list'
    return 'qq_other'
```

**判据简单可靠**：Q宠 id 和微信完全不重叠，不会混淆。

---

## 五、QQ 比微信好的三个地方

### 1. 发送按钮有 id

```
send_btn  Button  text='发送'  clickable=True
```

微信没有 id，只能靠 `text == '发送'` 找。如果微信改了按钮文字就失效。

### 2. 聊天页有标题

```
371  TextView  text='群聊A'
```

**这是最大的优势。** 微信聊天页标题是自绘的，UI 树里读不到，只能靠「返回列表比对预览」反推。

QQ 可以直接：

```python
if info['title'] and target not in info['title']:
    return False   # 身份不符，中止
```

### 3. 会话行本身可点击

```
aua  RelativeLayout  clickable=True
```

微信的 `kbq` 是 `clickable=False`，必须找父容器。QQ 直接点 `aua` 就行。

---

## 六、完全相同的部分（系统行为，跨 App 通用）

### 输入法面板吞掉第一次返回

**这是微信最贵的一个坑，QQ 完全重现。**

实测：

```
点输入框后：底部出现 'ADB Keyboard {ON}'
按返回后：  'ADB Keyboard {ON}' 消失，但仍在聊天页
再按返回：  → 会话列表
```

**结论：这是 Android 的系统行为，不是微信特有。**

所以微信的 `goto_list()` 逻辑可以原样复用到任何聊天 App。

### 其他通用项

| 行为 | 是否通用 |
|---|---|
| ADBKeyboard 广播输入 | ✅ 与 App 无关 |
| `ADB_CLEAR_TEXT` 清空 | ✅ |
| root `input tap` | ✅ |
| dump 服务崩溃需重连 | ✅ |
| 屏幕休眠需唤醒 | ✅ |
| 校验要区分位置 | ✅ |

---

## 七、实测数据

### 单条发送

| 起点 | dump 次数 | 耗时 |
|---|---|---|
| 列表页 | 4 | 5.7 秒 |
| 聊天页 + 输入法 | 6 | 6.2 秒 |

### 批量发送

| 条数 | 总耗时 | 每条平均 |
|---|---|---|
| 3 | 9.1 秒 | **1.37 秒** |

**QQ 的 dump 比微信快**：488ms vs 646-906ms（节点更少：137 vs 148+）

### 边界情况（5/5 通过）

```
✅ 从相机起步
✅ 屏幕休眠
✅ 聊天页 + 输入法开着
✅ 联系人 tab
✅ 目标会话不存在（正确报错不发送）
```

---

## 八、开发耗时

| 阶段 | 实际耗时 |
|---|---|
| 摸结构（2 次 probe） | ~15 分钟 |
| 写 send_qq.py | ~20 分钟 |
| 单条发送成功 | **第一次就通** |
| burst 模式 | ~10 分钟 |
| 边界测试 | ~10 分钟 |
| **合计** | **约 1 小时** |

**对比微信**：从零到稳定花了约 4 小时，踩了 13 个坑。

**QQ 只用了 1 小时，零新坑。**

原因：
1. 微信积累的经验（PATTERNS.md 八条规律）全部适用
2. 系统行为（输入法吞返回）已确认是通用的
3. QQ 的结构比微信更规范（有 id、有标题）
