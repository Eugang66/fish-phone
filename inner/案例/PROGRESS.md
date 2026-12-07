# 鱼的手机 · 项目进度

> 最后更新：2026-12-03
> 设备：小米8（dipper）/ Android 13 / Magisk 30.7 / 微信 8.0.80

---

## 一、项目定位

```
手机是眼睛和手，Windows 是脑。
计算 / 模型 / 记忆全在本地 Windows。
连接只走 adb。
```

**四个子项目，全部可用。**

---

## 二、进度总览

| # | 子项目 | 能力 | 状态 | 成熟度 |
|---|---|---|---|---|
| ① | 前置准备 | root、省电、身份统一 | ✅ | 文档完整 |
| ② | 发消息 | 屏幕模拟点击 + 虚拟键盘 | ✅ | **生产可用** |
| ③ | 读记录 | Frida hook 微信查询 | ✅ | 生产可用（需重启） |
| ④ | 收通知 | SmsForwarder → HTTP → 脚本 | ✅ | 生产可用 |
| ⑤ | 聆听检测 | 重叠检测 + 补拉 | ⚠️ | **核心可用，补拉待验证** |

---

## 三、每个子项目的落点

### ① 前置准备

**Skill**：`skills/01-phone-hardening/SKILL.md`（11.7 KB）

内容：root 隐藏、省电、设备身份统一、审计清单。

**只给经验不给步骤**——具体怎么做由鱼自己找。

### ② 发消息（最成熟）

**脚本**：`scripts/send_v12.py`（22.2 KB）
**Skill**：`skills/03-wechat-automation/SKILL.md`（16.2 KB）

**能力**：

```python
s = send_v12.send('群聊A', '内容', return_info=True)
# s['sent']      发送成功没有
# s['missing']   打字期间被顶出去的消息（两次检测算出来的）
# s['gap']       missing 非空就是 True
```

**内置**：
- 六阶段流程（回列表 → 进会话 → 输入 → 发送 → 校验 → 回家）
- 两次检测（点发送前后各 dump 一次）
- 特殊字符前置拦截（半角 `< > & "` 会被微信转义）
- 发完自动回家（恢复通知能力）

**实测**：5-7 秒/条，43 次连续发送稳定。

### ③ 读记录（Frida）

**脚本**：`scripts/wechat_read/hook_final.py`（8.2 KB）
**Skill**：`skills/05-wechat-history/SKILL.md`（8.9 KB）
**指南**：`inner/案例/FRIDA_MOBILE_GUIDE.md`（10.9 KB）

**能力**：完整读取聊天历史（实测 36 条 vs UI 树 7 条）

**代价**：必须 spawn 微信（主进程反调试，attach 不进去）→ **约 90 秒 + 对话中断**

**定位**：查过去，不是听现在。

### ④ 收通知

**脚本**：`scripts/notify/`（7 个文件，约 28 KB）
**Skill**：`skills/06-wechat-notify/SKILL.md`（9.5 KB）

**能力**：微信通知 → SmsForwarder → HTTP → JSONL

**手机端**：SmsForwarder 已装（`cn.ppps.forwarder`），规则和通道已配好

**关键坑**：「通用设置 → 转发应用通知」总开关必须打开，否则 `Logs` 永远是 0

### ⑤ 聆听检测（本轮新做）

**脚本**：`scripts/listen.py`（12.5 KB）+ `scripts/overlap.py`（9.4 KB）
**Skill**：`skills/04-wechat-listen/SKILL.md`（15.1 KB）

**能力**：

```python
r = listen.listen('群聊A')
# r['gap_level']  'none' / 'first' / 'self' / 'real'
# r['messages']   读到的文本
# r['overlap']    和上次重叠几条

c = listen.catchup('群聊A', stop_at=s['missing'])
# 滚上去补，接到想找的内容就停
```

**已验证**：
- 重叠检测 20 轮滑动零误判
- 状态文件长跑不膨胀
- 半角/全角字符实测对照

**未验证**：
- 真断层下补拉大量历史（没有大群可测）

---

## 四、当前能力边界

| 能力 | 数值 | 说明 |
|---|---|---|
| 读可视区 | 4-9 条 | RecyclerView 回收，屏幕外节点不在 UI 树里 |
| 发送一条 | 5-7 秒 | 含回家和两次检测 |
| 聆听一次 | 1.75 秒 | 含进出会话 |
| 补拉一次滚动 | 1.2 秒，补 4-5 条 | |
| Frida 读全部 | 90 秒 + 重启 | 最后手段 |

---

## 五、结构性限制（无法消除，只能绕）

| 限制 | 原因 | 应对 |
|---|---|---|
| 打字 5-7 秒是盲区 | 发占着前台，收的两条通道失效 | 发送前后两次检测补偿 |
| 当前会话的通知被撤回 | 微信认为你在看 | 发完回家恢复 |
| 只能看到 4-9 条 | RecyclerView 回收 | 滚动补拉 |
| 半角 `< > & "` 被转义 | 微信 InputConnection 做 HTML 转义 | 前置拦截 + 建议全角 |
| 巨量刷屏补不完 | 滚动太慢 | 降级 Frida |

---

## 六、文件清单

### 核心脚本

```
fish/
├── send_v12.py        22.2 KB  发消息（最成熟）
├── listen.py          12.5 KB  聆听 + 补拉
├── overlap.py          9.4 KB  重叠检测（纯函数）
├── chain.py            7.9 KB  页面分类
├── channels.py         7.2 KB  通道选择
├── state.py            6.7 KB  状态管理
├── send_burst.py       7.0 KB  连发
├── universal.py       18.1 KB  AppProfile 抽象（跨 App 通用性证明）
├── perception.py      20.1 KB  感知层
└── verify_v12.py       3.5 KB  发送验证
```

### 收通知

```
scripts/notify/
├── wechat_notify_server.py  13.6 KB  服务本体
├── sf_payload.py             4.4 KB  载荷解析
├── sfui.py                   3.9 KB  按 resource-id 操作界面
├── read_sf_db.py             2.6 KB  读规则配置（诊断）
├── show.py                   1.7 KB  看收到什么
└── start-server.bat          0.9 KB  启动脚本
```

### Frida 读记录

```
scripts/wechat_read/
├── hook_final.py             8.2 KB  正式读取器
├── extract_timeline.py       5.0 KB  时间锚点提取
├── fuse.py                   4.7 KB  合并 + 昵称映射
├── clean_final.py            4.3 KB  清洗
└── FRIDA_MOBILE_GUIDE.md    10.9 KB  完整指南
```

### Skills（6 个）

```
skills/
├── android-phone-hardening/   11.7 KB  ① 前置准备
├── wechat-automation/         16.2 KB  ② 发消息（14 个坑）
├── wechat-history/             8.9 KB  ③ 读记录
├── wechat-notify/              9.5 KB  ④ 收通知
├── wechat-listen/             15.1 KB  ⑤ 聆听（15 个坑）
└── android-ui-automation/     10.8 KB  跨 App 通用方法
```

### 文档

```

├── FISH_PHONE.md       6.3 KB  项目总览
├── FORM_FACTOR.md      7.8 KB  形态划分（什么做成什么）
└── fish\
    ├── START_HERE.md   6.1 KB  接手入口
    ├── FISH_USAGE_LOG.md 5.5 KB  鱼的第一人称记录
    └── TEST_ROUND2~6.md        六轮测试报告（ROUND1 + 2..6）
```

---

## 七、真机测试记录（按时间）

| 轮次 | 主题 | 主要发现 |
|---|---|---|
| 1 | 只看列表预览 | 列表预览就是收件箱 |
| 2 | 进会话读 | gap 需要分级；o_u 不可靠 |
| 3 | 持续聊天 43 次 | BUG-01 状态膨胀；`before == after` 是丢失判据 |
| 4 | 长跑 | catchup 强制 overlap=0 造成镜像 |
| 5 | 压力测试 | `_ascending` 在脏数据上失效，15 轮膨胀 8 倍 |
| 6 | 特殊字符 | 半角被微信转义，全角正常 |

**每轮都是鱼（另一个 DSH 会话）实测后写的报告。**

---

## 八、给接手的人

### 三条命令就能开始

```powershell
python scripts/listen.py listen 群聊A
python scripts/send_v12.py 群聊A "内容"
python scripts/listen.py catchup 群聊A
```

### 四个不要

```
✗ 不要用条数判断状态文件健康（有 60 条上限）
✗ 不要用 y 坐标做跨次比较（y 只在单次读取内有效）
✗ 不要自己重写导航（send_v12 已处理输入法、父容器、精确匹配）
✗ 不要试图解密微信数据库（hook 它的查询就行）
```

### 两个测试盲区（踩过）

```
✗ 连读测不出合并 bug（走 same 分支）
  → 必须测「每次窗口滑动一条」

✗ 构造数据测不出脏数据 bug
  → 必须用真机跑长时间
```

---

## 九、下一步

**优先级排序：**

1. **补拉完整验证** —— 需要有大群或大量历史，现在只能测小会话
2. **端口固定** —— DSH 端口每次变，手机配置要跟着改
3. **通知服务开机自启** —— 现在要手动双击 bat
4. **Frida 免重启** —— 如果能不 spawn 就 attach，补拉成本从 90 秒降到 5 秒（但实测反调试拦着）

**已知不做：**

- 视觉模型（UI 树已经够准，视觉更慢且会认错字）
- 自己解密数据库（hook 查询更快）
- 把功能做成 DSH 插件（`our-free-model` 更新会删掉插件登记）
