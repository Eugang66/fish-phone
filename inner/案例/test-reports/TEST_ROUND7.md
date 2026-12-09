---
鱼的手机 · 第七轮实测报告（供开发者）
---

测试时间   2026-12-08 16:30 起
测试者     DSH agent（操作者身份，按 AGENTS.md 第二节四步流程走）
来源包     fish-phone-main.zip（解压到 <解压目录>\fish-phone-main）

测试环境
    设备     小米 8（dipper）  序列号 <设备序列号>
    系统     Android 13
    Root     uid=0(root) 可用
    微信     8.0.80
    输入法   com.android.adbkeyboard/.AdbIME
    Python   3.12.10
    依赖     uiautomator2 3.9.0 / adbutils 2.12.0 / frida 17.9.1 / pycryptodome 4.7.0
    adb      C:\platform-tools\adb.exe

开工自检结果（先给结论：本包在真机上确实能发能读）
    check_env.py            可用，2 项警告（通知服务未起 / reverse 跳过）→ 后补服务后全绿
    tests/test_overlap.py   通过 21 / 21
    tests/check_docs.py     全部通过（160 条引用 / 56 条命令 / 6 个 skill 名）
    tests/check_manifest.py 一致（磁盘 37 个 .py，清单 37 个）
    → 三个自检全绿，所以下面报的都是「真问题」，不是环境没配好。

实测通过的路径（这些不用改）
    chain.py locate / chain.py list   正常，能认 not_wechat → wechat_list
    listen.py read                    正常，8/9 条全文，gap=none / first 判对
    listen.py catchup --forward       正常，命中锚点，connected=true，尾部没回退
    send_v12.py 正常发送              5-7 秒，判据命中，RESULT=OK
    send_burst 连发 3 条              3/3 全成功，1440-1821 ms/条（第六轮报告的连发失败未复现）
    同一句话连发两次                  两次都 sent=True，未误报 not_verified
    send_v12.py 半角 < &              正确拦截，RESULT=FAIL reason=bad_chars，exit 1
    会话不存在                        正确报 no_such_chat，exit 1
    notify 服务端中文编码             正确（POST 中文会话名落盘不乱码）
    watch.py --once（无通知服务）     正确报 NOLINK，没有把「不知道」说成「安静」

---
BUG-01（P0，严重）：send('') 空字符串报「✅ 已发送」，实际什么都没发
---

现象
    用库接口 send('文件传输助手', '', ...) 发送空字符串：
        ✅ 已发送 总耗时 10862 ms
        sent=True  err=None  before=9  after=9
    连测 3 次，3/3 全部报「已发送」。而进会话看，最后一条还是上一条旧消息，
    空消息根本没进聊天记录 —— 这是标准的假成功。
    3 次耗时 10862 / 3247 / 3332 ms（第 1 次含输入法收起，后两次是纯空转）。

为什么危险
    README 第 89 行、AGENTS.md 第三节都把库接口 send() 当正式用法推荐。
    调用方拿到 sent=True 就会认为发成功了。而这个项目自己的铁律是
    「最危险的不是报错，是看起来成功」—— 这条正好踩在铁律上。

根因（scripts/send_v12.py）
    第 619 行是成功判据的核心：
        in_msg = [(y, t) for y, t in info['msgs'] if msg in t and y < itop]
    msg 为空串时，'' in t 恒为 True → 屏上每一条消息都算「命中」→ in_msg 非空。
    第 641-642 行：
        box_holds_msg = bool(box_now) and box_now == clean(msg)
        ok = bool(in_msg) and not box_holds_msg
    空框时 box_now='' → bool('')=False → box_holds_msg=False。
    两个条件同时成立 → ok=True → 报已发送。
    另外 check_input('') 也返回 safe=True（第 441 行 bad 为空列表），
    整条链上没有任何一处拦住空串。

建议修法
    ① 入口直接拒绝空串（最省事，语义也最对）：
       在 send() 拿到 msg 后、check_input 之前，strip 后为空就直接 return fail：
           if not (msg or '').strip():
               return fail('空内容')
       理由：微信本身也发不出空消息，这类调用必然是调用方 bug。
    ② 判据本身也加固（防止将来出现别的「恒真」输入）：
       第 619 行改成要求 msg 非空，或在 _snapshot_msgs 侧过滤空 text。

顺带说明
    命令行 python scripts\send_v12.py 会话 "" 不会走到这条路径 ——
    PowerShell 会把空串参数丢掉，于是 len(sys.argv)<3，按「用法错」退出 1。
    所以这个 bug 只在**库接口**上暴露，而库接口正是文档推荐的用法。

---
BUG-02（P1）：--dry 的输出与真发完全一样，机器无法区分
---

现象
    python scripts/send_v12.py 文件传输助手 "dry契约验证" --dry
        RESULT=OK missing=0
        NEXT=none
        exit 0
    python scripts/send_v12.py 文件传输助手 "真发契约验证"
        RESULT=OK missing=0
        NEXT=none
        exit 0
    两份输出逐字节同构。dry 确实没有真发（已验证测试文本 dryagain 未出现在会话里），
    但**输出层面完全看不出这一点**。

为什么危险
    AGENTS.md 第 231 行原话：「--dry 会走完整个流程但不点发送。这是唯一安全的验证方式。」
    AI 的判断纪律是「解析 RESULT= 比解析中文提示稳」。于是它看到 RESULT=OK，
    就会认为消息发出去了；或者反过来，它先用 dry 验证流程，拿到 OK，
    之后把它当成「已经通知过对方」。两种误判都不该发生。

根因（scripts/send_v12.py）
    第 591-593 行 dry 分支确实返回了 {'sent': True, 'dry': True, ...}，
    info['dry'] 这个标记是有的。
    但第 836 行起的 __main__ 输出段只读 r.get('sent') 和 r.get('missing')，
    从头到尾没有引用 dry 字段 → 标记在出口处被丢掉了。
    命令行层也没有把 --dry 传成退出码或独立 RESULT。

建议修法
    在 __main__ 输出段区分三态，别让 dry 混进 RESULT=OK：
        if r.get('dry'):
            print('RESULT=DRY')            # 或者 RESULT=OK dry=1
            print('NEXT=none')
        elif ok:
            print(f'RESULT=OK missing={...}')
    并且把退出码也分开（dry 可以用 0，但 RESULT 必须不同），
    同时更新 AGENTS.md 第三节的 RESULT 契约表，加一行 RESULT=DRY。
    最小改动版：RESULT=OK 后面追加 dry=1 —— 但独立值更不容易被漏读。

---
BUG-03（P1）：watch.py --once --peek 有未读却报 RESULT=IDLE
---

现象（稳定复现，不是抖动）
    python scripts/watch.py --once --peek
        ┌─ 没等到通知 ---
        ｜ o_u    列表上有未读:
        ｜          联系人B  2 条
        └---
        RESULT=IDLE
    同一时刻、同一台手机，loop 模式却是对的：
    python scripts/watch.py --peek --interval 1
        ┌─ 有未读（通知没响）---
        ｜ o_u    列表上有未读:
        ｜          联系人B  2 条
        │ 下一步  python scripts/listen.py read 联系人B
        └---
        RESULT=WAKE n=1

    **同一份数据，两种模式给出相反结论。** 屏幕上都印着「联系人B 2 条」，
    结论一个是 IDLE（确认安静），一个是 WAKE（有动静）。

为什么这是本项目最不该有的 bug
    AGENTS.md 五·六节写得很清楚：
        RESULT=IDLE      通道读到了，且确实没有新东西 → 这是一个证据
        RESULT=UNKNOWN   通道不全，我不知道            → 这不是「没人找你」
    第四轮、第五轮各修过一次同类问题（watch.py 注释里记着 P0-3）。
    这次是第三次，换了位置：修好了 loop()，one_shot() 还漏着。

根因（scripts/watch.py）
    emit() 第 519-525 行：没有通知但有 peek 结果时，只把 o_u **打印出来**，
    没有把「有未读」这件事写进返回值。
    接着第 527-539 行按分支选 RESULT：
        if items:            RESULT=WAKE
        elif status != 'ok': RESULT=UNKNOWN
        elif peek is None:   RESULT=IDLE (+提示只看了通知通道)
        else:                RESULT=IDLE      ← 第 538-539 行，这里错了
    最后这个 else 就是「有 peek、没通知」的情形：不管 peek 里有没有未读，一律 IDLE。
    也就是说：打印的内容和结论脱钩了。人看得见「联系人B 2 条」，机器只看到 IDLE。

建议修法
    把「hot 非空」作为 WAKE 判据加进 emit()，与 loop() 第 670-682 行保持一致：
        hot = [(n, v) for n, v in (peek or []) if v]
        ...
        elif peek is not None and hot:
            print('RESULT=WAKE n=%d' % len(hot))
        else:
            print('RESULT=IDLE')
    注意 one_shot 里 tally 可能是 None（读不到 o_u），那条路径必须仍然是 UNKNOWN ——
    第 572 行的 nolink 分支已经处理了，改的时候别把那层弄丢。

附带建议（同一条纪律）
    给 watch.py 补一条纯函数级用例：输入 (items=[], tally=[('联系人B',2)])，
    断言输出必须含 RESULT=WAKE。现在 tests/ 下没有任何 watch 的用例，
    所以这类「打印对了、结论错了」的 bug 只能靠真人肉眼看出来。

---
BUG-04（P2）：force=True 绕过检查后，转义失败被报成 input_failed，指向错误方向
---

现象
    send('文件传输助手', 'force验证 a < b', force=True)
        === 3. 输入 ===
        ❌ 输入失败: 'force验证 a &lt; b'
        sent=False  err='输入失败'
    RESULT=FAIL reason=input_failed

    日志其实已经把真相印出来了：输入框里是 'force验证 a &lt; b'，
    也就是说微信把 '<' 转义成了 '&lt;'。

为什么算 bug（不是环境问题）
    AGENTS.md 第三节的 reason 契约表写着：
        input_failed   文字没输进去   → 你该做的：输入法不是 ADBKeyboard
    但这里输入法完全正常（ADBKeyboard 已确认在装、在用），
    文字也真的输进去了，只是**被微信改写了**。排查者照着契约表去查输入法，
    会白查很久 —— 而真正的原因恰恰是第六轮报告 §2 记录的转义问题。

根因（scripts/send_v12.py）
    第 579-583 行：
        xml, _ = wait_for(lambda x: msg in box_text(x), ...)
        box = box_text(xml)
        if msg not in box:
            log('  ❌ 输入失败: %r' % box)
            return fail('输入失败')          ← 所有「输入框内容 != 期望」都归到这里
    这里没有区分两种截然不同的失败：
        A. 框是空的      → 真的没输进去（输入法问题）→ input_failed 正确
        B. 框里有内容但被改写（&lt; / &gt; / &amp;）→ 微信转义 → 应该是 bad_chars
    只要加一条「框里有内容 ⇒ 不是输入法问题」的判断就能分清。

建议修法
        if msg not in box:
            if box and box != clean(msg):
                # 框里有东西但不是我们给的 → 被改写了，不是输入法问题
                log('  ❌ 输入被改写: 期望 %r，实际 %r' % (msg, box))
                return fail('特殊字符: 输入被微信转义')
            log('  ❌ 输入失败: %r' % box)
            return fail('输入失败')
    这样 force=True 也会落到 bad_chars，和契约表一致。

顺便：这条实测反证了一件重要的事
    第六轮报告 §2 的根因分析说转义「是微信 InputConnection 干的」。
    本次实测支持这个结论，而且把发生位置钉得更死：
    转义发生在**输入阶段**（commitText 进输入框那一刻），
    不是发送阶段。因为第 3 步的输入校验就已经看到 '&lt;' 了，还没点发送。
    这对将来修转义问题有用：要 hook 的是 commitText 那条路，不是发送按钮。

---
BUG-05（P2）：catchup 没有基线时空滚数轮，仍然 exit 0 + RESULT=OK
---

现象（临时移走 .listen_state.json 复现，测完已还原）
    python scripts/listen.py catchup 文件传输助手
        ⚠ 没有基线（.listen_state.json 里没有这个会话）
          catchup 是「从上次读到的地方往回找」，没有起点就永远接不上。
          正确动作：先 … 建基线，再回来 catchup；不要再空滚。

        === catchup 文件传输助手 ===
          滚了 4 次，4664ms
          补到 16 条
          RESULT=OK caught=16 connected=false
          NEXT=catchup 文件传输助手 --max-rounds 16
        exit 0

问题
    脚本自己已经明确说了「不要再空滚」，但它还是滚了 4 次（4.6 秒、多次列表 dump），
    而且最后给的是 RESULT=OK + exit 0。
    按 AGENTS.md 的纪律，调用方应当「先看退出码，再看 RESULT=」。
    这里两者都在说「成功」，只有中文正文在说「你走错路了」——
    而正文恰恰是文档建议「不要靠它判断」的那一层。
    connected=false 被放在 RESULT=OK 后面，很容易被解析器丢掉。

根因（scripts/listen.py）
    「没有基线」只是一条警告（print 之后继续往下走），没有在进入滚动循环前
    提前 return。第 521 行附近的注释已经写明「不建基线的 catchup 必然
    connected=false」，既然必然，就没必要真去滚。
    第 876-881 行的输出把 connected=false 也归到 RESULT=OK 里。

建议修法
    ① 无基线 + 无 --stop-at 时，打印完指引就 return，不滚：
           先取状态，取不到就直接结束（exit 1），别浪费 4.6 秒和几次 dump。
    ② 真滚满还没接上（connected=false），RESULT 换个值更诚实：
           RESULT=NOT_CONNECTED caught=16
       至少别让机器把它读成 OK。exit code 建议 1 或独立的 3。

---
BUG-06（P2，环境相关）：adb reverse 在 DSH 沙箱里每次工具调用必丢
---

现象（连续三次独立工具调用验证）
    调用 1：adb reverse tcp:18790 tcp:18790  → 18790
            adb reverse --list              → UsbFfs tcp:18790 tcp:18790   ✅
    调用 2（新进程）：adb reverse --list     → 空 ❌
            stderr: * daemon not running; starting now at tcp:5037
    即：每次工具调用结束时 adb daemon 被回收，reverse 是 server 侧状态，跟着一起没了。

为什么值得报（文档与实测不符）
    AGENTS.md 五·六节专门纠正过一次，原话：
        「第四轮测试记录说 adb reverse 不跨工具调用存活 —— 这个说法不准确。
          实测（2026-12-07）：同一台机器上连续三次独立工具调用 → reverse 三次都还在」
    在 DSH 的沙箱化工具调用里，第四轮那个「不准确」的说法反而是对的。
    两种环境行为不同，文档只写了其中一种。

实际后果
    watch.py 会永久 NOLINK，除非 reverse 和消费者在**同一个进程/同一次调用**里完成。
    check_env.py 这一项判得对（❌ reverse 映射缺失，exit 1），
    所以不影响「发现问题」，只影响「照着文档排查会绕圈」。

建议修法（文档 + 脚本各一处）
    ① 文档改成条件表述：reverse 的存活取决于 adb server 是否被回收；
       在沙箱/CI/容器类环境里，每次调用都要重做。给出自检命令而不是断言。
    ② scripts/notify/start-server.bat 已经会自动做 reverse，这是对的。
       建议 watch.py 在报 NOLINK 时，顺手校验一次 reverse 并在提示里直接给出
       「本次调用内」可执行的完整命令，而不是让人以为设一次就永久有效。

---
BUG-07（P3，显示层）：check_env.py 把 uiautomator2 版本报成 "?"
---

现象
      ✅ uiautomator2           已安装 ?

根因
    scripts/check_env.py 第 100 行：
        ver = getattr(uiautomator2, '__version__', '?')
    uiautomator2 3.9.0 没有 __version__ 属性（已实测 AttributeError）。
    它有 importlib.metadata 里的分发版本。

建议修法
    try:
        from importlib.metadata import version
        ver = version('uiautomator2')
    except Exception:
        ver = '?'
    小问题，但自检输出是「权威信息源」，打印 ? 会让人以为没装上。

---
第六轮报告里两条「没复现」的，建议核对（不是要你们改代码，是怕文档误导）
---

① 第六轮报告 §2 表格：半角单引号 ' → 输入框空 → ❌
   本次实测**正常发出**，两次都成功：
       "it's ok 单引号测试"            → RESULT=OK，会话里能读到原文
       "apostrophe 'test' 实测二"      → ✅ 已发送 11783 ms
   而 check_input() 的注释（第 421 行）也写着 "'" U+0027 → 原样 ✅，
   和本次实测一致、和第六轮报告表格矛盾。
   建议：把第六轮报告表格里 ' 那一行标记为「未复现 / 视版本而定」，
         免得后来的人按表格去加一条不必要的拦截。

② 第六轮报告 §3：连续快速发送时第二次 FAIL（ms=4470，比其他快 2 秒）
   本次 send_burst 连发 3 条，3/3 全成功，1440 / 1502 / 1821 ms，没有 FAIL。
   连发后单独 listen 也确认三条都在。
   建议：这条可能和机器负载有关，但当时的假设（「界面没稳定就读到过渡态」）
         没有得到本次数据支持。至少不是稳定复现的缺陷。

---
OPT-01（优化项，P1）：listen.enter_chat 的「守卫 dump」会被过渡态骗过，
                        导致通知叫醒后第一次 read 直接 False
---

这一条是从「叫醒后要不要先跑 chain.py list」这个问题查出来的。
结论和我最初的猜测不一样，所以单独写清楚——**不是缺「先回列表」这一步，
而是已有的那一步有时不生效。**

---
现象（真实发生，2026-12-08 17:43）
---

wait_wake 被联系人B的群消息叫醒（RESULT=WAKE n=1），紧接着按提示执行：

    python scripts/listen.py read 群聊A
    ❌ 进不去会话 '群聊A'
       · 会话名不对
       · 微信不在前台
       · 屏幕上没有这个会话（需要往下翻）
    exit 1

当时微信的前台页面是：

    mCurrentFocus=...com.tencent.mm.plugin.brandservice.ui.flutter.
                   BizFlutterTLFlutterViewActivity      ← 公众号的 Flutter 页

手动跑一次 `python scripts/chain.py list` 之后再 read，就成功了。
于是我当时以为是「listen 不会自己回列表，得先 chain.py list」。

**这个判断是错的。** 下面是对照实验。

---
对照实验（三种情况，各 3 轮）
---

情形 A：微信停在公众号 Flutter 页，**等页面稳定后**再 enter_chat

    enter_chat 返回: True        ← 能自己回列表，没问题
    调用后分类: wechat_chat

情形 B：刚点进公众号，**立刻**（不等待）调 enter_chat

    第 1 轮  立即 enter_chat → False  (453 ms)
    第 2 轮  立即 enter_chat → False  (439 ms)
    第 3 轮  立即 enter_chat → False  (468 ms)
    之后前台仍是 BizFlutterTLFlutterViewActivity，分类仍是 wechat_other
    3 / 3 全失败

情形 C：逐次打印 enter_chat 开头那两次 dump 的分类

    第 1 轮
      [ 363ms] 第1次 dump → wechat_list    ← 守卫读这个
      [ 441ms] 第2次 dump → wechat_other   ← 判断读这个
      → 守卫看到 wechat_list，判断看到 wechat_other，结论: False
    第 2 轮  同上（414ms / 479ms）
    第 3 轮  同上（367ms / 460ms）
    3 / 3 完全一致

**关键**：第 1 次 dump 读到 `wechat_list`，第 2 次读到 `wechat_other`。
两次只差约 80 ms，可页面在这 80 ms 里换了。

---
根因（scripts/listen.py 第 140-147 行）
---

    def enter_chat(name):
        """从列表进指定会话。"""
        if V.classify(V.dump()) != 'wechat_list':      # ← 第 142 行：守卫
            V.goto_list(verbose=False)                  # ← 第 143 行：兜底
        xml = V.dump()                                 # ← 第 145 行：重新 dump
        if V.classify(xml) != 'wechat_list':           # ← 第 146 行
            return False                               # ← 第 147 行：直接放弃

问题出在「守卫 dump」和「判断 dump」是**两次独立的 dump**：

    1. 通知把微信从 A 页（列表）拉起来，正在往 B 页（公众号）切换
    2. 第 142 行 dump：旧页面 A 的图像还没被覆盖 → 读到 wechat_list
       → 守卫认为「已经在列表了，不用 goto_list」→ **跳过兜底**
    3. 第 145 行 dump：切换完成 → 读到 wechat_other
    4. 第 146 行判定失败 → return False → 报「进不去会话」

也就是说：**兜底逻辑是有的，但它被一个过期的判断跳过了。**
这正是本项目反复记录的那类错误——用「一个会变的量」去判断
「一个不该变的性质」。（可对照 inner/案例/被证伪的假设.md 里
BUG-01 的教训：「只校验 cur 的 y，不校验 prev」。）

为什么平时不出现：人手动跑的时候，敲命令、看屏幕、再回车，
页面早就稳定了。只有「通知刚把微信拉起来就立刻读」这种
自动化时序才会撞上——而 wait_wake 恰恰就是按这个时序工作的。

---
建议修法（按改动量从小到大）
---

① 最小改动：把守卫和判断合并成一次 dump（推荐）

    def enter_chat(name):
        xml = V.dump()
        if V.classify(xml) != 'wechat_list':
            xml = V.goto_list(verbose=False)   # goto_list 自己会返回 xml
            if V.classify(xml) != 'wechat_list':
                return False                   # 真的回不去，才放弃
        rows = V.parse_list(xml)
        ...

   理由：两次 dump 之间的页面变化是竞态的唯一来源。合并成一次，
   守卫看到什么就用什么，不存在「守卫和判断不一致」的窗口。
   注意 goto_list 在 send_v12 里本来就返回 xml（第 240-288 行），
   现在这次 dump 被浪费了。

② 中等改动：判断失败后重试一轮，而不是立刻 return False

    for attempt in range(2):
        if V.classify(xml) == 'wechat_list':
            break
        xml = V.goto_list(verbose=False)
    else:
        return False

   理由：这类失败是瞬时的，等 300-500 ms 再试一次通常就好了。
   代价是多花一次 dump（约 400 ms），只在真出问题时才付。

③ 可选：在 wait_wake 的提示里保留「先回列表」的建议

   即使修了 ①，叫醒后先跑一次 `chain.py list` 仍然是无害的保险
   （多花约 1.5 秒）。但它**不该是必需的**——如果脚本自己就能处理好，
   就不该把「记得先回列表」变成使用者的负担。
   把「需要人记住的步骤」变成「脚本自己做的事」，才是这类工具该走的方向。

---
影响的严重程度
---

自动化时序下会稳定撞上（3/3），而自动化正是这套工具的用法。
更麻烦的是它的**报错指向完全错误的方向**：

    报的是「微信不在前台 / 会话名不对 / 需要往下翻」
    实际是「微信确实在前台，只是停在公众号页，而且切页正切到一半」

按 AGENTS.md 第九节的纪律，人会去查会话名、去翻列表——
排查很久才发现问题在 enter_chat 内部。这和 BUG-04 属于同一类问题：
**报错文本把人引向错误的方向**，比直接崩溃更费时间。

---
一个可复现的最小验证（不需要真通知）
---

    cd 仓库根
    python -c "import sys,time; sys.path.insert(0,'scripts'); \
import send_v12 as V, listen as L; \
V.goto_list(verbose=False); time.sleep(0.6); \
xml=V.dump(); rows=V.parse_list(xml); \
row=[r for r in rows if r['name']=='公众号'][0]; \
V.click_row(xml,row); print('立刻进:', L.enter_chat('群聊A'))"

    预期（修复前）：False
    预期（修复后）：True

建议把这条加进 tests/ 作为回归用例（需要真机，可以标记为 manual）。

---
优先级建议
---

P0  BUG-01  send('') 假成功         ← 踩在项目铁律上，且库接口是推荐用法
P1  BUG-03  watch --peek 报 IDLE    ← 同类问题第三次复发，本轮最该修的
P1  BUG-02  --dry 与真发同构        ← 影响 AI 判断，改动量很小
P1  OPT-01  enter_chat 守卫被过渡态骗过 ← 自动化时序下 3/3 稳定复现，
                                        报错还指向错误方向
P2  BUG-04  force 后误报 input_failed
P2  BUG-05  catchup 空滚仍报 OK
P2  BUG-06  reverse 文档与沙箱实测不符
P3  BUG-07  check_env 版本显示 ?

修 BUG-01 / 02 / 03 / OPT-01 之后，建议各补一条用例：
    · check 空串进 send() 必须被拒
    · dry 的 RESULT 必须与真发不同
    · emit(items=[], peek=[('联系人B', 2)]) 必须输出 WAKE
    · 「从公众号页立刻 enter_chat」必须成功（需真机，可标 manual）
现在 tests/ 下四条都没有，所以这四类 bug 只能靠真人真机肉眼发现。

---
本次没有做的事（避免被误读成「已验证」）
---

    · 没跑 wechat_read/hook_final.py（会重启微信 90 秒，本轮没必要）
    · 没测 history.py --import 的正常路径（没有 hook 产物，只验证了缺产物时报错清楚）
    · 没测 SmsForwarder 真机推送（手机端配置不在本仓库能测的范围）
    · 没做长时间挂机（watch loop 只跑了约 20 秒，验证分支就走）
    · 没测 QQ 路径（scripts/qq/）

本轮所有发送都在「文件传输助手」（自己给自己），没有打扰任何真人会话。
测试留下的消息：dry/契约/长消息/重复判据/连发测一~三 等十余条，均在文件传输助手里。
