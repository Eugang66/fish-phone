# 形态划分 · 什么做成什么

> 本项目最值钱的产出不是代码，是「哪部分该做成什么形态」的判断。
> 这份文档记录实测得到的边界，不是推测。

---

## 一句话结论

```
需要主动执行、碰 adb/网络、要常驻   → 脚本
教鱼怎么判断、什么时候用什么        → Skill
需要接进 DSH UI、要 DSH 管生命周期  → 插件
无法自动化、或一次性的事            → 纯文档
```

---

## 一、脚本

### 判据

只要满足**任意一条**，就该做成脚本：

```
· 需要调 adb
· 需要监听端口
· 需要在后台常驻
· 执行有明确的前后顺序和状态
· 需要读写文件
```

### 本项目的脚本

| 脚本 | 作用 | 为什么是脚本 |
|---|---|---|
| `send_v12.py` | 发微信消息 | 要调 adb、有六阶段流程 |
| `wechat_read/hook_final.py` | 读聊天记录 | 要起 Frida、要解析二进制 |
| `notify/wechat_notify_server.py` | 收通知 | 要监听端口、要常驻 |
| `notify/sf_payload.py` | 解析载荷 | 纯函数，但被服务调用 |
| `chain.py` | 页面分类/探测 | 要 dump UI 树 |

### 脚本的三个必守纪律

**1. 单例**

```powershell
# 改完代码，先确认旧的真的死了
Get-NetTCPConnection -LocalPort 18790 -State Listen
```

我踩过：三个 python 进程抢一个端口，改了半天代码不生效。
最坑的是 bat 的自动重启——**它会在你杀掉子进程后 5 秒重新拉起**。
杀之前要先杀父 cmd。

**2. 每步验证**

```python
# ❌ 只看返回值
su('input tap 540 400')

# ✅ 校验效果
before = classify(dump())
su('input tap 540 400')
after = classify(dump())
if after != expected:
    raise RuntimeError('点击没生效')
```

`input tap` 在非 root shell 下**返回 0 但什么也没做**。

**3. 不假设状态**

```python
# ❌ 假设在会话列表
su('input tap 540 400')      # 点进了公众号

# ✅ 先确认
if classify(dump()) == 'wechat_list':
    su('input tap 540 400')
```

我用盲点点进过公众号和朋友圈。

---

## 二、Skill

### 判据

满足**全部**才该做成 Skill：

```
· 是「怎么判断」而不是「怎么做」
· 鱼需要在不问人的情况下自己决定
· 有分支：不同情况走不同路
```

### 本项目的 Skill

| Skill | 教什么 |
|---|---|
| `wechat-automation` | 六阶段发送清单、13 个坑 |
| `wechat-history` | Frida 方案的时序、四个坑 |
| `wechat-notify` | 通知部署的六个坑、排查顺序 |
| `android-ui-automation` | 跨 App 的 8 条规律 |
| `android-phone-hardening` | root 隐藏、省电、身份统一 |

### Skill 必须写成清单，不能写成散文

**这是一个真实的教训。**

我最初写的 `SKILL.md` 是几千字的准则，结果自己执行时**绕过去了**——
因为它是「文档」，不是「约束」。

改成可勾选的清单后才有用：

```markdown
## 阶段 1：确认在会话列表

□ 当前页面是 wechat_list？
    dump → 检查是否含 com.tencent.mm:id/kbq

□ 在聊天页？
    检查是否含 android.widget.EditText

□ 输入法面板在吗？
    屏幕 y > 2100 区域是否有 'ADB Keyboard'
    在 → 按一次返回，确认它消失（页面不变是正常的！）
```

每步配一句 **「我怎么知道这步成功了」**，答不出来就是这步没过。

### Skill 里必须有「绝对不要做的事」

```markdown
## 绝对不要做的事

✗ 用 Activity 名判断页面      微信全叫 LauncherUI
✗ 用「y 相等」分组会话列表     预览比会话名低 68px
✗ 点文字节点中心               它 clickable=False
✗ 只看「文字存在」判定发送成功   输入框里也有字
✗ 输入法开着时把「返回无效」当失败  那是收输入法
```

**负面清单比正面步骤更防错。** 正面步骤做错了会报错，负面清单里的事做了会静默出错。

---

## 三、插件

### 判据

只有满足**全部**才做插件：

```
· 需要出现在 DSH 的 UI 里（设置页、侧边栏）
· 需要 DSH 帮忙管生命周期
· 或者需要用 DSH 的 session / agent / 工具注册
```

**只提供 HTTP 接口的话，脚本就够了，不需要插件。**

### 本项目的结论：不用插件

`dsh-our-free-model` 每次更新会重写 profile 的 `bundles` 列表：

```json
// 更新前
"bundles": ["dsh-base", "dsh-web-app", "our-free-model", "bili-whale", "wechat-notify"]

// our-free-model 更新后
"bundles": ["dsh-base", "dsh-web-app", "our-free-model"]
```

**后两个被删了。** 插件在这个环境里不稳定，所以收通知改成了独立脚本。

### 如果将来非要用插件

**三个必须知道的 API 事实**（都是文档里没写的，我试错试出来的）：

**1. `webServer.register` 的 `kind` 不是 HTTP 方法**

```javascript
// ❌ 错的
ctx.webServer.register({ kind: 'post', path: '/x', handler })

// ✅ 对的，kind 只能是 'exact' 或 'prefix'
ctx.webServer.register({ kind: 'prefix', path: '/x', handler })
// 方法在 handler 里自己判断 req.method
```

用错的话所有请求都进同一个 handler（我实测：GET 被当成 POST 处理，报 `empty body`）。

**2. bundle 不能 import `@deepseek-ai/*`**

```
Error: Cannot find package '@deepseek-ai/schemastery'
       imported from plugin/xxx/index.js
```

插件目录在 DSH 安装目录外，那里没有 `node_modules`。

参照 `dsh-bili-whale`——它只用 Node 内置模块，不 import 任何 DSH 包。

**3. `config` 是 `apply` 的第二个参数**

```javascript
// ❌ 错的
apply(ctx) {
  const cfg = ctx.config    // throws: cannot get property "config" without inject
}

// ✅ 对的
apply(ctx, config) {
  const port = config?.port ?? 18790
}
```

### 插件形态的完整模板

`plugin/wechat-notify/` 里有一个能跑的插件——它现在是废弃状态，
但代码是对的，将来需要插件时可以直接参考。

---

## 四、纯文档

### 判据

```
· 无法自动化（人的决策、外部条件）
· 或一次性的事（只做一次，以后不用）
· 或「会撞什么墙」这种经验
```

### 本项目的纯文档内容

| 内容 | 为什么只能写文档 |
|---|---|
| root 的前置条件 | 取决于设备、ROM、人的风险偏好 |
| 微信通知格式的演变 | 历史记录，仅供理解 |
| 「为什么这个坑存在」 | 解释性，不能变成代码 |
| 踩坑记录 | 教训，不是流程 |

### 写「会撞什么墙」，不写「第一步做这个」

你给的约束：

> 「我们只提供经验，不用教鱼，鱼会自己找」

所以文档里这样写：

```markdown
## 会撞的墙

· Android 13 上 IMEI 拿不到（权限收紧，普通 root 不行）
· 微信 8.0.48+ 有反 Frida 检测，直接 attach 主进程会失败
· MIUI 对通知使用权有额外校验，settings put 会被回滚

## 怎么判断绕过去了

· frida 能 enumerate 到主进程 → 成功
· cmd notification allow_listener 后 Allow 列表里有它 → 成功
```

**给判据，不给步骤。**

---

## 五、四种形态的边界总结

| 想要什么 | 用什么 | 反例 |
|---|---|---|
| 跑代码、碰硬件、常驻 | 脚本 | 用 Skill 写「怎么跑脚本」是绕弯 |
| 教判断、给分支 | Skill | 把步骤写进脚本就失去了灵活性 |
| 进 DSH 界面 | 插件 | 只想提供 HTTP 就别做插件 |
| 传经验 | 文档 | 自动化不了的事硬写成脚本会失败 |

---

## 六、给下一个人的建议

如果你要扩这个项目，先问自己三个问题：

```
1. 这东西要「执行」还是「判断」？
   执行 → 脚本     判断 → Skill

2. 需要出现在 DSH 界面里吗？
   需要 → 插件     不需要 → 脚本 + Skill

3. 有办法在无人值守下跑通吗？
   能 → 脚本       不能 → 文档写清楚「为什么不能」
```

**最省事的路径永远是：脚本干活，Skill 教怎么用，不碰插件。**

