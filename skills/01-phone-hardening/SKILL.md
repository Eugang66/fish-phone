---
name: android-phone-hardening
description: 手机环境不对时的排查依据——App 报「设备环境异常」、adb 连不上或频繁掉线、待机耗电异常、root 被检测、通知收不到。含实测检查清单、根因链和回滚方法。
whenToUse: check_env.py 报阻塞、adb 行为忽好忽坏、或某个 App 认定设备不安全时。排查环境问题读这里，不要从它推出「要重做一台手机」。
---

# Android 手机预处理与体检

> 本文件是**执行清单 + 根因记录**，不是一键脚本。
> 基线：小米 8（dipper）/ HyperOS OS1.0.2.0.TMNCNXM / Android 13 / Magisk 30.7，2026-11-28 实测。
> **换设备后每一条都要重新验证，不要照抄命令。**

---

## 零、总原则

```
1. 先体检，再动手      只读调查完成之前不做任何修改
2. 每步都能回滚        改之前存备份和原始值
3. 结论要有证据        实测数据 > 理论推断
4. 不为了「看起来做了事」而改
```

第 3 条最容易被违反。有过一次教训：判断「换 I/O 调度器能提速」，
实测三轮平均差异 4.9%，小于轮次间波动 ±15%——**结论是没区别**。
如实报告比给出热闹的改动更有价值。

---

## 阶段一：只读体检（不动任何东西）

### 1.1 确认设备身份是否自洽

**移植 ROM 的典型症状：同一个系统里混着几台手机的指纹。**

```bash
adb shell getprop ro.product.bootimage.device     # 应为设备自身代号
adb shell getprop ro.product.mod_device
adb shell getprop ro.soc.model
adb shell getprop ro.product.board
adb shell getprop ro.build.fingerprint
```

实测遇到过的混乱状态：

```
ro.product.bootimage.device = beryllium    ← 另一台机器的代号
ro.product.mod_device       = thyme_pre    ← 又是另一台
ro.soc.model                = sm6150       ← 与实际 SoC 冲突
ro.product.board            = sdm845       ← 与上面冲突
ro.odm.build.fingerprint    = ...:8.1.0...  ← 停在旧版本
```

**判定方法**：用三重独立证据确认真实硬件，不要相信任何单一属性。

```bash
adb shell cat /proc/cpuinfo | grep Hardware
adb shell cat /sys/devices/soc0/machine
adb shell wm size
adb shell ls /vendor/etc/init/ | grep -i <soc>     # 厂商 HAL 按真实硬件命名
```

三者一致 + 厂商 HAL 文件名匹配 = 属性里的冲突值纯粹是错误字符串。

### 1.2 检查系统信任库是否被注入证书

**这是二手设备最高优先级的安全检查。** 抓包工具会把根证书写进系统信任库，
之后这台机器上所有 App 的 HTTPS 都可被中间人解密。

```bash
# 系统信任库条目数（正常值因 ROM 而异，但应能对上官方基线）
adb shell su -c "ls /system/etc/security/cacerts | wc -l"

# 用户区注入的证书
adb shell su -c "ls -la /data/misc/user/0/cacerts-added/"

# 逐个看主题，找抓包工具的名字
adb shell su -c "for f in /system/etc/security/cacerts/*; do \
  openssl x509 -inform der -in \$f -noout -subject 2>/dev/null; done" | grep -i -E 'proxy|charles|fiddler|mitm'
```

**实测踩到的坑**：恶意证书是**物理写在只读系统分区**里的，不是模块挂载的。
删用户证书、禁用模块都移除不掉，必须在系统分区层面屏蔽（用 Magisk 模块 overlay）。

### 1.3 检查残留代理配置

```bash
adb shell settings get global http_proxy
adb shell su -c "grep -l 'ProxyHost' /data/misc/wifi/*.conf 2>/dev/null"
adb shell dumpsys wifi | grep -i proxy
```

**坑**：直接编辑 `WifiConfigStore.xml` 会被 Wi-Fi 框架用内存值回写覆盖。
必须用框架自己的命令：

```bash
adb shell su -c "cmd wifi forget-network <netId>"
```

### 1.4 检查遗留的可疑应用

```bash
adb shell pm list packages -3          # 第三方应用
adb shell su -c "cat /data/adb/magisk.db 2>/dev/null"   # root 授权记录
```

判断标准（实测遇到过的四类）：

| 特征 | 判断 |
|---|---|
| 混淆包名 + 零网络端点 + 申请静默安装权限 + 有 root 授权 | **最危险**，纯本地载荷 |
| SSL unpinning 工具 | 抓包工具，应删 |
| `targetSdk=22` 的老工具 | 可疑，应删 |
| 与应用列表隐藏功能重复的模块 | 与 Shamiko 重叠，可删 |

### 1.5 检查 root 隐藏链路的真实状态

**这一项决定了银行/支付类 App 能不能用。**

```bash
# Magisk 配置：内置 zygisk 与 denylist 的实际值
adb shell su -c "cat /data/adb/magisk.db" | strings | grep -E 'zygisk|denylist'

# Zygisk Next 的自报状态（它会在日志里明确说是否冲突）
adb shell su -c "logcat -d | grep -i 'zygisk'"

# 内核真实值 vs 属性值（不一致说明有人在 resetprop）
adb shell cat /proc/cmdline | tr ' ' '\n' | grep -i verifiedbootstate
adb shell getprop ro.boot.verifiedbootstate
```

**实测根因链**（最有价值的一条）：

```
内置 Zygisk 开着（zygisk=1）
  + Zygisk Next 也装了，但官方要求关掉内置的
  → 两者冲突，Zygisk 注入失败
  → Shamiko 完全没有生效
  → Denylist 还是关的（denylist=0），名单里只有 2 条
  → 结果：应用看到一台「有完整 root 痕迹」的手机
```

**所以「App 报设备异常」不必先怀疑 ROM，先查这条链。**

---

## 阶段二：安全清理

按风险从高到低，每步做完验证再进下一步。

```
□ 1. 移除/屏蔽注入的系统信任库证书
     系统分区里的 → 用 Magisk 模块 overlay 屏蔽（不能直接删）
     用户区的     → 直接删

□ 2. 禁用证书注入模块（把模块目录清空并 touch 禁用标记）
     adb shell su -c "rm -rf /data/adb/modules/<name>/*"
     adb shell su -c "touch /data/adb/modules/<name>/disable"

□ 3. 清掉残留代理（用 cmd wifi forget-network，不要手改 xml）

□ 4. 卸载遗留工具包

□ 5. 撤销可疑应用的 root 授权
```

**验证**（每次清理后都跑一遍，看到 0 才算完成）：

```bash
adb shell su -c "ls /data/misc/user/0/cacerts-added/ 2>/dev/null | wc -l"   # 期望 0
adb shell settings get global http_proxy                                    # 期望 null
adb shell su -c "ls /data/adb/modules/" | grep -i trust                     # 应已禁用
```

---

## 阶段三：修复 root 隐藏

```
□ 1. 关闭 Magisk 内置 Zygisk
     adb shell su -c "magisk --sqlite \"UPDATE settings SET value=0 WHERE key='zygisk'\""

□ 2. 启用 Denylist
     adb shell su -c "magisk --sqlite \"UPDATE settings SET value=1 WHERE key='denylist'\""

□ 3. 把需要隐藏 root 的应用加进名单（按包名逐个加）
     adb shell su -c "magisk --denylist add <pkg>"

□ 4. 删除功能重复的框架（多个隐藏机制叠加 = 更多可检测特征）
```

**关键认知**：`ro.boot.verifiedbootstate` 从内核真实值被改成 `green`，
这是 **Shamiko 自己的标准行为**（它会统一伪装 20 多个属性），不是恶意修改。
它本身不是问题；问题是 Shamiko 当时根本没在运行。

**验证**：

```bash
adb shell su -c "logcat -d | grep -i zygisk" | grep -E 'zygote|zygote_secondary'
# 期望两项都打勾，且没有 "Please disable built-in zygisk" 之类的告警
```

---

## 阶段四：省电

### 4.1 先归因，不要先套优化

```bash
adb shell dumpsys batterystats --charged > batterystats.txt
# 重点看：Computed drain vs actual drain、各项占比、Top 应用
```

实测发现的三类真异常：

| 现象 | 实测数据 | 根因 |
|---|---|---|
| Wi-Fi 待机耗电 | 1459 mAh，占 36% | `wifi_scan_always_enabled = 1` |
| 传感器占用超过开机时长 | 19天21小时（设备只开机 7天22小时） | 应用传感器监听未释放 |
| 唤醒锁长时间持有 | 2 小时 30 分 | 推送常驻进程 |

### 4.2 常见的可修项

```bash
□ adb shell settings put global wifi_scan_always_enabled 0
□ adb shell settings put global wifi_scan_throttle_enabled 1
□ adb shell settings put global adaptive_battery_management_enabled 1
□ adb shell settings put global app_standby_enabled 1
□ adb shell device_config put activity_manager idle_after_inactive_to 900000
□ adb shell cmd appops set <pkg> WAKE_LOCK ignore        # 逐应用
□ adb shell am set-standby-bucket <pkg> restricted       # 逐应用
```

**注意区分**：省电和「保留推送」经常冲突。
实测做法是——限制后台运行和唤醒锁，但**保留推送通道**，两者不矛盾。

### 4.3 验证

```bash
adb shell dumpsys sensorservice | grep -c 'third-party'   # 第三方占用期望 0
adb shell settings get global wifi_scan_always_enabled    # 期望 0
```

---

## 阶段五：统一设备身份（改属性，有风险）

**只在阶段一确认了「真实硬件」之后做，且只改矛盾项。**

### 5.1 改之前必须做的安全排查

```bash
# 确认没有系统逻辑依赖这个属性
adb shell su -c "grep -rn 'ro.soc.model' /vendor/etc/init/ /system/etc/init/"
adb shell su -c "grep -rn 'on property:ro.soc' /vendor/etc/init/ /system/etc/init/"
```

**实测结论**：init 脚本里没有任何逻辑按 `ro.soc.model` 的值分支，
厂商 HAL 是按硬件名硬编码的，所以改这个值安全。

**如果发现 init 依赖它，就不要改。**

### 5.2 实现方式

用 Magisk 模块在 `post-fs-data.sh` 里用 `resetprop -n` 修正：

```bash
# post-fs-data 阶段早于 zygote，App 从启动那一刻就看不到错误值
# 有值比对逻辑，已经正确的不重复写
# 只改矛盾项，不碰已正确的属性
```

**为什么必须在 `post-fs-data`**：晚于 zygote 的话，早启动的应用已经读到了错误值。

### 5.3 验证

属性：全部目标项在重启后依然生效。
硬件：相机、指纹、传感器、音频、Wi-Fi、蓝牙、屏幕全部正常，致命异常 0。

**这是「改属性有风险」的具体含义**：一次改错可能导致开不了机或硬件失灵。
所以必须：先备份全部属性快照 → 只改矛盾项 → 重启验证 → 逐项检查硬件。

```bash
adb shell getprop > props-before.txt      # 备份
# ...改...
adb shell getprop > props-after.txt
# 重启后逐项比对
```

---

## 最终验收清单

**每一项的「为什么是这个期望值」写在同目录的
[环境判据.md](环境判据.md) 里** —— 那边记录了每条的测量方式、
正常范围和实测出处。这里只给结论，判据在那边。

一次性跑完，每项都要符合期望值：
```
=== SECURITY ===
  rogue CA in system trust store : 0
  user CA dir entries            : 0
  static proxy leftover          : 0
  leftover tool packages         : 0

=== ROOT HIDING ===
  built-in zygisk (want 0)       : 0
  denylist enabled (want 1)      : 1
  denylist entries               : > 0（按实际装的 App 数）
  zygisk next zygote status      : OK

=== POWER ===
  wifi_scan_always_enabled       : 0
  adaptive battery               : 1
  third-party sensor holders     : 0

=== IDENTITY ===
  /proc/cpuinfo Hardware         : 与 ro.soc.model 一致
  ro.product.*                   : 全部指向设备自身代号
  build fingerprint              : 各部分一致
```

---

## 回滚方法（每步都要有）

```
证书屏蔽  → sh block_rogue_ca.sh remove
省电设置  → sh power_tune.sh revert
内置 Zygisk → 恢复原值（注意：会让 Zygisk Next 再次失效）
设备属性  → 移除 Magisk 模块 + reboot
```

**必须保留的备份**：

```
magisk.db.bak             Magisk 配置
<恶意证书>.pem            原件，留证
wcs.bak.xml               Wi-Fi 配置
props-before.txt          全部属性原始快照
已卸载的 APK              留证
```

---

## 什么时候该考虑换系统

先修配置，不要急着刷机。实测结论：

```
「App 用不了」= root 隐藏配置错误   → 可原地修
「耗电」      = Wi-Fi 休眠 + 后台策略 → 可原地修
「卡」        = UFS 2.1 老化 + 老 SoC 跑新系统 → 软件层无解
```

**只有最后一条是硬件瓶颈。** 前两条都不需要换 ROM。

换系统前先确认：LineageOS 一类明确声明不规避完整性检测的系统，
会和银行/支付类 App 直接冲突——如果这是需求，先排除这类方案。
