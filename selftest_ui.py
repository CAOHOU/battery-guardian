# -*- coding: utf-8 -*-
"""
界面冒烟测试 —— 分阶段验收吸附 / 收起 / 锁定 / 固定 逻辑。

运行：python selftest_ui.py
退出码 0 = 全部通过，1 = 有失败。

会真的开窗口，跑完自动关闭。不依赖磁盘上的 config/stats，
每次都从默认值开始，避免上一轮状态污染下一轮。
"""
import ctypes
import io
import os
import sys
import tempfile
import time
import traceback
import tkinter as tk

ctypes.windll.shcore.SetProcessDpiAwareness(1)
import battery_guardian as bg

FAILS = []
SOUNDS = []          # 收集 play_alert 的调用，测试期间不真的响
STAGES = []          # 已执行的阶段名，用来让「半途夭折」和「跑完有失败」可区分


def on_callback_exception(*exc_info):
    """Tk 回调里的异常必须计入 FAILS，不能只打印。

    独立全项目审查 P1-2：原来这里挂的是
        lambda *a: traceback.print_exception(*a)
    于是 `after` 回调里抛的异常完全不影响退出码——单条跑
    `python selftest_ui.py` 得到 rc=0、末行「全部通过」，FAILS 还是空的。
    统一门禁靠禁止词 Traceback 兜住了，但 README 和交接说明都允许单条跑，
    所以这条假绿在门禁之外是真实存在的。
    """
    traceback.print_exception(*exc_info)
    FAILS.append("Tk 回调异常")


def pump(root, sec=0.7):
    end = time.time() + sec
    while time.time() < end:
        root.update()
        time.sleep(0.015)


def settle(root, app, timeout=3.0):
    """等到滑动动画真的结束，而不是靠固定睡眠。"""
    end = time.time() + timeout
    while time.time() < end:
        root.update()
        if not app._animating:
            root.update()
            return True
        time.sleep(0.01)
    return False


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS  {name}")
    else:
        print(f"  FAIL  {name}   {detail}")
        FAILS.append(name)


def edge_gap(app):
    """到所停靠那条边的距离；未停靠时返回 None。"""
    sw = app.hud.winfo_screenwidth()
    if app.dock_edge == "left":
        return app.hud_x
    if app.dock_edge == "right":
        return sw - (app.hud_x + app.hud_w)
    return None


def make_app(root, pct, dock):
    cfg = bg.default_config()
    cfg["dock_edge"] = dock
    cfg["poll_seconds"] = 60          # 别让 tick 打断测试
    app = bg.App(root, cfg, bg.default_stats(), demo_pct=pct)
    app._grace_until = time.time() + 9999   # 关掉自动收起
    app._last_hover = time.time() + 9999
    return app


def teardown(app):
    app._alive = False
    for w in (app.hud, app.dialog, app.failsafe_win, app.banner,
              app.ledger_win, app.about_win, app.fail_win, app.thresh_win):
        if w is not None:
            try:
                w.destroy()
            except tk.TclError:
                pass


def stage(title):
    STAGES.append(title)
    print(f"\n[{title}]")


def run(root, pct, dock, expect_collapse=True):
    app = make_app(root, pct, dock)
    pump(root, 0.5)

    stage(f"电量 {pct}% / 停靠 {dock}")
    check("贴边无缝隙", edge_gap(app) == 0, f"gap={edge_gap(app)}")
    check("初始为展开", not app.collapsed)
    check("宽度为完整宽度", app.hud_w > app.px(150), f"w={app.hud_w}")
    # 随机变异抽样发现的盲区：初始值被改成 True 会跳过整个断电计数
    check("初始未标记断电", app._incident_flag is False)
    check("ESC 长按初始未就绪", app.key_ok is True)
    check("浮条置顶", bool(app.hud.attributes("-topmost")))

    stage("收起")
    can = app._can_collapse()
    # 这条必须断言，不能靠分支——否则把 collapse_lock_below 改坏也不会报错
    check(f"收起许可={'允许' if expect_collapse else '拒绝'}"
          f"（collapse_lock_below 生效）",
          can is expect_collapse, f"实际 can={can}")
    app.collapse()
    ok = settle(root, app)
    check("收起动画在 3 秒内结束", ok, f"animating={app._animating}")
    if can:
        check("收起后宽度=彩条", app.hud_w == app.px(6), f"w={app.hud_w}")
        check("收起后仍贴边", edge_gap(app) == 0, f"gap={edge_gap(app)}")
        check("状态标记为已收起", app.collapsed)
    else:
        check("低电量时拒绝收起",
              not app.collapsed and app.hud_w > app.px(200),
              f"w={app.hud_w} collapsed={app.collapsed}")

    stage("展开")
    app.expand()
    ok = settle(root, app)
    check("展开动画在 3 秒内结束", ok, f"animating={app._animating}")
    check("展开后恢复完整宽度", app.hud_w > app.px(200), f"w={app.hud_w}")
    check("展开后仍贴边", edge_gap(app) == 0, f"gap={edge_gap(app)}")
    check("状态标记为已展开", not app.collapsed)

    stage("点击固定")
    before = app.pinned
    app._on_click()
    pump(root, 0.3)
    check("点击切换 pinned", app.pinned != before)
    if app.pinned:
        check("固定后禁止收起", not app._can_collapse())
    app._on_click()
    pump(root, 0.3)

    stage("拖动")
    class _E:
        x_root = 600
        y_root = 300

    class _E2:
        # 必须真的移动超过阈值（4px），否则会被判成单击——
        # 那正是修复「点一下没反应」时加的行为。
        x_root = 640
        y_root = 300

    app._drag_start(_E())
    check("拖动开始时清空标记", app._dragged is False)
    app._drag_move(_E2())
    # 随机变异抽样发现的盲区：把 `if not self._dragged` 的 not 去掉，
    # 整段（标记 + 解除停靠）都被跳过，拖了等于没拖
    check("拖动后标记为已拖动", app._dragged is True)
    check("拖动后解除停靠", app.dock_edge is None, f"dock={app.dock_edge}")
    app._drag_end(_E2())
    pump(root, 0.2)

    # 手抖不该被当成拖拽，否则单击会被吃掉
    app._drag_start(_E())
    class _E3:
        x_root = 602       # 只动 2px
        y_root = 301
    app._drag_move(_E3())
    check("手抖 2px 不算拖拽", app._dragged is False)
    app._dragged = False

    stage("拖离边缘 → 解除停靠")
    app._dragged = True
    app.hud_x = app.hud.winfo_screenwidth() // 2
    app.hud_y = app.px(200)
    app.dock_edge = None
    app.free_x = app.hud_x
    app.collapsed = False
    app._sync_geometry()
    app.render_hud()
    pump(root, 0.3)
    check("解除停靠后不再贴边", edge_gap(app) is None)
    check("未停靠时禁止收起", not app._can_collapse())

    stage("右键菜单")
    # 菜单项用索引定位，插一项就可能错位。这条钉住索引与标签的对应关系。
    labels = []
    for i in range(app.menu.index("end") + 1):
        try:
            labels.append(app.menu.entrycget(i, "label"))
        except tk.TclError:
            labels.append("(sep)")
    check("菜单里有「开机自启」", "开机自启" in labels, str(labels))
    check("菜单索引指向「安静到明早」",
          labels[app._menu_morning_idx].startswith("安静到明早"),
          f"idx={app._menu_morning_idx} label={labels[app._menu_morning_idx]}")

    teardown(app)
    pump(root, 0.2)


def run_desktop(root):
    """台式机：没有电池时不能出现 -1%，也不该显示「连续 N 天」。"""
    app = make_app(root, 50, "right")
    pump(root, 0.3)

    stage("台式机（无电池）")
    app.power = {"ac": True, "pct": None, "secs": None,
                 "charging": False, "has_battery": False}
    app.level = "ac"
    app.render_hud()
    pump(root, 0.2)

    texts = [app.canvas.itemcget(i, "text")
             for i in app.canvas.find_all() if app.canvas.type(i) == "text"]
    check("不出现 -1%", not any("-1" in t for t in texts), str(texts))
    check("显示「无电池」", any("无电池" in t for t in texts), str(texts))
    check("不显示连续天数", not any("连续" in t for t in texts), str(texts))

    # has_battery 缺省时必须按"有电池"处理。缺省成 False 的话，
    # 笔记本会被判成台式机：百分比消失、显示"无电池"。
    app.power = {"ac": False, "pct": 80, "secs": None, "charging": False}
    app.level = "calm"
    app.render_hud()
    pump(root, 0.2)
    texts2 = [app.canvas.itemcget(i, "text")
              for i in app.canvas.find_all() if app.canvas.type(i) == "text"]
    check("缺 has_battery 时仍显示百分比",
          any("80%" in t for t in texts2), str(texts2))
    check("缺 has_battery 时不显示无电池",
          not any("无电池" in t for t in texts2), str(texts2))

    teardown(app)
    pump(root, 0.2)


def run_hover(root):
    """hover 判定：感应带 / 容差 / 收起等待。

    原来整条 hover 路径零覆盖——测试全程直接调 expand()/collapse()，
    所以把感应带改成 0 像素、容差改成 0、等待改成 60 秒，测试照样全绿。
    """
    app = make_app(root, 80, "right")
    pump(root, 0.4)
    stage("hover 判定")

    sw = app.hud.winfo_screenwidth()
    tol = app.px(6)
    cx = app.hud_x + app.hud_w // 2
    cy = app.hud_y + app.hud_h // 2

    check("命中浮条内部", app._pointer_over(cx, cy))
    check("容差内仍算悬停", app._pointer_over(app.hud_x - tol + 1, cy), f"tol={tol}")
    # 四条边都要测：判定是一行里四个 <=，只测左边会漏掉另外三个
    check("左边缘算命中", app._pointer_over(app.hud_x - tol, cy), f"tol={tol}")
    check("右边缘算命中",
          app._pointer_over(app.hud_x + app.hud_w + tol, cy), f"tol={tol}")
    check("上边缘算命中", app._pointer_over(cx, app.hud_y - tol), f"tol={tol}")
    check("下边缘算命中",
          app._pointer_over(cx, app.hud_y + app.hud_h + tol), f"tol={tol}")
    check("超出容差不算悬停",
          not app._pointer_over(app.hud_x - tol - app.px(5), cy))

    # 收起态：6px 太细，贴边用 px(30) 的感应带
    app.collapsed = True
    app.hud_w = app._bar_w()
    band = app.px(30)
    check("收起态感应带命中", app._pointer_over(sw - band + 1, cy),
          f"band={band} x={sw - band + 1}")
    check("收起态远离边缘不命中",
          not app._pointer_over(sw - band - app.px(20), cy))

    # 收起等待阈值。这里必须用绝对值（1 秒 / 2 秒），
    # 不能引用 bg.HOVER_COLLAPSE_DELAY_S —— 那样把常量改成 60 测试也跟着变，永远绿。
    app.collapsed = False
    app._grace_until = time.time() - 1
    now = time.time()
    app._last_hover = now - 1.0
    check("离开 1 秒还不收起", app._hover_decision(-100, -100, now) is None)
    app._last_hover = now - 2.0
    check("离开 2 秒要收起",
          app._hover_decision(-100, -100, now) == "collapse")

    # 收起态鼠标进感应带 → 展开
    app.collapsed = True
    app.hud_w = app._bar_w()
    check("收起态进感应带 → 展开",
          app._hover_decision(sw - 1, cy, now) == "expand")

    teardown(app)
    pump(root, 0.2)


def run_fit(root):
    """_fit 的尺寸必须含边框 / 标题栏占位，否则内容被裁。"""
    app = make_app(root, 80, "right")
    pump(root, 0.3)
    stage("_fit 尺寸")

    win = tk.Toplevel(root)
    win.geometry("200x120+60+60")
    win.update()
    dw = max(0, win.winfo_rootx() - win.winfo_x())
    dh = max(0, win.winfo_rooty() - win.winfo_y())

    wrap = tk.Frame(win, width=300, height=80)
    wrap.pack()
    win.update_idletasks()
    req_w, req_h = wrap.winfo_reqwidth(), wrap.winfo_reqheight()

    got = {}
    orig_center = app._center
    app._center = lambda w, ww, hh: got.update(w=ww, h=hh)
    pad_x, pad_y = app.px(24), app.px(20)
    app._fit(win, wrap, pad_x, pad_y)
    app._center = orig_center

    exp_w = req_w + 2 * pad_x + dw
    exp_h = req_h + 2 * pad_y + dh
    # 若 dw=0，宽度断言就退化成「不含 dw 也成立」，等于白测。先确认可测。
    check("窗口边框占位可测（dw>0）", dw > 0, f"dw={dw}")
    check("宽度含边框占位", got.get("w") == exp_w,
          f"got={got.get('w')} 期望={exp_w} dw={dw}")
    check("高度含标题栏占位", got.get("h") == exp_h,
          f"got={got.get('h')} 期望={exp_h} dh={dh}")

    # 真实 _center（selftest_layout 把它整个替换掉，等于零覆盖）
    sw, sh = win.winfo_screenwidth(), win.winfo_screenheight()
    app._center(win, 400, 300)
    win.update()
    check("水平居中", abs(win.winfo_x() - (sw - 400) // 2) <= 3,
          f"x={win.winfo_x()} 期望={(sw - 400) // 2}")
    check("垂直在 1/3 处", abs(win.winfo_y() - max(0, (sh - 300) // 3)) <= 3,
          f"y={win.winfo_y()} 期望={max(0, (sh - 300) // 3)}")

    win.destroy()
    teardown(app)
    pump(root, 0.2)


def run_slide_frames(root):
    """收起动画要有中间帧，不能一帧跳到底。"""
    app = make_app(root, 80, "right")
    pump(root, 0.4)
    stage("收起动画帧数")

    sw = app.hud.winfo_screenwidth()
    full = app.hud_w
    lo, hi = sw - full, sw - app._bar_w()

    xs = []
    orig = app.hud.geometry

    def rec(spec=None):
        if spec:
            try:
                xs.append(int(spec.split("+")[1]))
            except (IndexError, ValueError):
                pass
        return orig(spec)

    app.hud.geometry = rec
    app.collapse()
    settle(root, app)
    app.hud.geometry = orig

    mids = {x for x in xs if lo < x < hi}
    check("收起过程有足够中间帧", len(mids) >= 5,
          f"中间帧 {len(mids)} 个")

    teardown(app)
    pump(root, 0.2)


def run_force_expand(root):
    """危险档位必须强制展开：收起的浮条在 25% 时要自己滑出来。"""
    app = make_app(root, 25, "right")
    pump(root, 0.4)
    stage("危险档位强制展开")

    app.collapsed = True
    app.hud_w = app._bar_w()
    app._sync_geometry()
    check("前置：浮条已收起", app.collapsed and app.hud_w == app._bar_w())

    app.tick()
    ok = settle(root, app)
    check("tick 后自动展开", ok and not app.collapsed,
          f"animating={app._animating} collapsed={app.collapsed}")

    teardown(app)
    pump(root, 0.2)


def run_escalation_l3(root):
    """L3「该不该再放大」的决策——覆盖率报告指出的最大盲区。

    原来 run_dialog_grow() 是**直接调 app._push_dialog()** 的，绕过了
    _handle_escalation 里那个 `elif now >= self.dialog_next_push` 判断。
    于是「放大之后长什么样」测了，「什么情况下该放大」没测：
    把 >= 改成 >、或者把 dialog_next_push 的赋值删掉，212 条断言一条都不会红。
    """
    app = make_app(root, 18, "right")          # 18% 落在 dialog 档
    pump(root, 0.5)
    stage("L3 放大决策")

    app.muted_until = 0
    app._open_dialog()
    pump(root, 0.3)
    check("前置：确认框已弹出", app.dialog is not None)
    check("前置：当前是 dialog 档", app.level == "dialog", app.level)

    g0 = app.dialog_grow
    # 还没到时间：不许动
    app.dialog_next_push = time.time() + 60
    app._handle_escalation(time.time())
    pump(root, 0.2)
    check("未到时间不放大", app.dialog_grow == g0, f"{g0} -> {app.dialog_grow}")

    # 时间到了：必须放大一档
    app.dialog_next_push = time.time() - 1
    app._handle_escalation(time.time())
    pump(root, 0.4)
    check("到时间才放大", app.dialog_grow == g0 + 1, f"{g0} -> {app.dialog_grow}")

    # 电量读不到时必须早退。这条防的是「pct=None 还继续往下判等级」：
    # 就算 level 碰巧是 dialog、时间也到了，也不该拿未知电量去推动界面。
    g1 = app.dialog_grow
    app.power = {"ac": False, "pct": None, "secs": None,
                 "charging": False, "has_battery": True}
    app.level = "dialog"
    app.dialog_next_push = time.time() - 1
    app._handle_escalation(time.time())
    pump(root, 0.2)
    check("电量为 None 时不动作", app.dialog_grow == g1, f"{g1} -> {app.dialog_grow}")

    teardown(app)
    pump(root, 0.2)


def run_hover_loop(root):
    """hover 循环真的会调 expand/collapse，而不只是算出结论。

    原来只测了 _hover_decision 这个纯函数，_hover_loop 里那两句
    `self.expand()` / `self.collapse()` 一次都没执行过——把整个 elif 删掉
    测试照样绿，而用户会看到浮条再也不收起。
    """
    app = make_app(root, 80, "right")          # 80% 高于锁定阈值，允许收起
    pump(root, 0.6)
    stage("hover 循环派发")

    orig = app._hover_decision
    try:
        # 必须从「已收起」开始。否则 expand 那条断言是空的：
        # app 建出来本来就是展开态，不管有没有调 expand() 都会通过。
        # 这个漏洞是 A/B 抓出来的——把 if action == "expand" 改成 if False，
        # 那条断言照样绿。
        app.collapse()
        pump(root, 1.2)
        check("前置：已收起", app.collapsed)

        # 不再手动调 _hover_loop()：它在 __init__ 里就以 120ms 周期跑起来了。
        # 每条断言都等真实定时器 —— 这样「忘了重排 after」会让后面的状态切换
        # 根本不发生，测试才会红。手动调 4 次只能证明派发分支能工作，
        # 证明不了循环还活着（专家评审 C2：删掉 after 重排后 243 项仍全绿）。
        app._hover_decision = lambda mx, my, now: "expand"
        pump(root, 0.6)
        check("收到 expand 就展开", not app.collapsed)

        # 收起这一条同理：必须先保证处于展开态，否则「已经收起了」会让
        # collapse 断言无条件成立。用直接调 expand() 来铺前置条件，
        # 不依赖上面那条派发是否正常——两条断言各自独立。
        app.expand()
        pump(root, 0.8)
        check("前置：已展开", not app.collapsed)

        app._hover_decision = lambda mx, my, now: "collapse"
        pump(root, 1.2)
        check("收到 collapse 就收起", app.collapsed)

        # 第三次切换：证明循环还在被重排（前两次可能只是初始定时器的余波）
        # 先把状态强制成「已收起」——否则上一条失败时状态还停在展开，
        # 「再次展开」会无条件成立（A/B 抓到的空断言）。
        app.collapse()
        pump(root, 1.2)
        check("前置：再次收起", app.collapsed)
        app._hover_decision = lambda mx, my, now: "expand"
        pump(root, 0.6)
        check("循环仍在调度（再次展开）", not app.collapsed)

        # 返回 None 时两边都不该动
        app._hover_decision = lambda mx, my, now: None
        before = app.collapsed
        pump(root, 0.5)
        check("无动作时不改变状态", app.collapsed == before)
    finally:
        app._hover_decision = orig

    teardown(app)
    pump(root, 0.2)


def run_thresholds_dialog(root):
    """右键菜单 → 电量阈值…：改 5 条线，校验不过要报错且不落盘。

    校验用 check_thresholds，和 _sanitize_config 是两套口径：
    那边静默压回，这边必须报错——不能把用户刚填的数悄悄改掉。
    """
    app = make_app(root, 80, "right")
    pump(root, 0.4)
    stage("阈值设置弹窗")

    labels = []
    for i in range(app.menu.index("end") + 1):
        try:
            labels.append(app.menu.entrycget(i, "label"))
        except tk.TclError:
            pass
    check("右键菜单里有「电量阈值…」", "电量阈值…" in labels, str(labels))

    app.open_thresholds()
    pump(root, 0.3)
    check("弹窗已打开", app.thresh_win is not None)
    check("弹窗尺寸正常",
          app.thresh_win.winfo_width() > 200 and app.thresh_win.winfo_height() > 150,
          f"{app.thresh_win.winfo_width()}x{app.thresh_win.winfo_height()}")
    check("初始值等于当前配置",
          app._thresh_vars["fail_safe"].get() == str(app.cfg["thresholds"]["fail_safe"]),
          app._thresh_vars["fail_safe"].get())

    # 非法：提示低于建议 → 报错、不改配置、窗口不关
    app._thresh_vars["hint"].set("10")
    app._thresh_vars["nudge"].set("30")
    app._save_thresholds()
    pump(root, 0.1)
    check("非法输入要报错", app._thresh_err.cget("text") != "",
          app._thresh_err.cget("text"))
    check("非法输入不改配置", app.cfg["thresholds"]["hint"] == 50,
          str(app.cfg["thresholds"]["hint"]))
    check("非法输入不关窗", app.thresh_win is not None)

    # 非法：安全线填 0 → 等于关掉保底层，必须报错（H-1）
    app._thresh_vars["hint"].set("50")
    app._thresh_vars["fail_safe"].set("0")
    app._save_thresholds()
    pump(root, 0.1)
    check("安全线 0 要报错", "安全线" in app._thresh_err.cget("text"),
          app._thresh_err.cget("text"))
    check("安全线 0 不改配置", app.cfg["thresholds"]["fail_safe"] == 8,
          str(app.cfg["thresholds"]["fail_safe"]))
    check("安全线 0 不关窗", app.thresh_win is not None)
    app._thresh_vars["fail_safe"].set("8")

    # 合法：改安全线 8 → 5，落盘（demo 下 _save_cfg 不写盘，先关掉 demo）
    app.demo = False
    app._thresh_vars["hint"].set("50")
    app._thresh_vars["fail_safe"].set("5")
    app._save_thresholds()
    pump(root, 0.3)
    check("合法输入已写入内存配置", app.cfg["thresholds"]["fail_safe"] == 5,
          str(app.cfg["thresholds"]["fail_safe"]))
    check("合法输入后窗口关闭", app.thresh_win is None)
    saved = bg._load_json(bg.CFG_PATH, {})
    check("已落盘到 config.json",
          saved.get("thresholds", {}).get("fail_safe") == 5,
          str(saved.get("thresholds")))

    teardown(app)
    pump(root, 0.2)


def run_threshold_reconcile(root):
    """改阈值后已开的窗口要跟着变（M-1）；写盘失败要回滚并报错（M-4）。"""
    # 7% + 默认安全线 8% → 保底层档
    app = make_app(root, 7, "right")
    pump(root, 0.4)
    stage("改阈值后的状态收敛")
    check("前置：7% 落在保底层", app.level == "fail_safe", app.level)

    app.cfg["fail_safe_countdown"] = 999
    app._open_failsafe()
    pump(root, 0.3)
    check("前置：保底层窗口已开", app.failsafe_win is not None)

    # 安全线降到 5 → 7% 不该再算保底层，倒计时窗口要收掉
    new_th = dict(app.cfg["thresholds"])
    new_th["fail_safe"] = 5
    err = app._apply_thresholds(new_th)
    pump(root, 0.3)
    check("改阈值不报错", err is None, str(err))
    check("保底层窗口已关闭", app.failsafe_win is None)
    check("等级已重算为 dialog", app.level == "dialog", app.level)

    # 确认框同理：15% 在 dialog 档，把 dialog 降到 10 → 等级变 nudge，框要关
    teardown(app)
    pump(root, 0.2)
    app = make_app(root, 15, "right")
    pump(root, 0.4)
    check("前置：15% 落在确认框档", app.level == "dialog", app.level)
    app._open_dialog()
    pump(root, 0.3)
    check("前置：确认框已开", app.dialog is not None)
    new_th = dict(app.cfg["thresholds"])
    new_th["dialog"] = 10
    err = app._apply_thresholds(new_th)
    pump(root, 0.3)
    check("确认框随阈值关闭", app.dialog is None)
    check("等级已重算为 nudge", app.level == "nudge", app.level)

    # 写盘失败：回滚配置并返回错误（M-4）
    old_save = bg._save_json
    bg._save_json = lambda *a, **k: False
    try:
        app.demo = False
        before = dict(app.cfg["thresholds"])
        new_th = dict(before)
        new_th["fail_safe"] = 6
        err = app._apply_thresholds(new_th)
    finally:
        bg._save_json = old_save
    check("写盘失败要报错", err and "保存失败" in err, str(err))
    check("写盘失败要回滚", app.cfg["thresholds"] == before,
          str(app.cfg["thresholds"]))

    teardown(app)
    pump(root, 0.2)


def run_esc_timer(root):
    """ESC 长按计时必须能被抬手取消。

    没测到的分支是 `if self._esc_timer:` 为真那一支——也就是
    「按下后 1.5 秒内抬手」这个最常见的操作。删掉 after_cancel，
    抬手后计时器仍会烧完并触发一次 ESC 动作。
    """
    app = make_app(root, 15, "right")
    pump(root, 0.5)
    stage("ESC 计时取消")
    check("前置：确认框已弹出", app.dialog is not None)

    app.muted_until = 0
    app._esc_down(None)
    check("按下后计时器已排上", app._esc_timer is not None)
    app._esc_up(None)
    check("抬手后计时器被取消", app._esc_timer is None)

    # 只断言 _esc_timer is None 是不够的：删掉 after_cancel 之后那行赋值
    # 照样把标志清成 None，测试还是绿。真正的行为是「计时不会烧完」——
    # _esc_fire 会调 mute(30)，所以盯 muted_until。
    pump(root, 1.8)                      # 超过 1.5 秒的计时长度
    check("抬手后计时不会烧完触发", app.muted_until == 0, app.muted_until)

    # 再抬手一次：没有计时器时不能抛异常（走 if 为假那一支）
    app._esc_up(None)
    check("重复抬手不抛异常", app._esc_timer is None)

    teardown(app)
    pump(root, 0.2)


def run_dialog_grow(root):
    """「没插电的话，这个窗口会再大一圈」——这个承诺必须真的兑现。

    实测：408 → 453 → 498 → 543（每档 +45px），第 4 次封顶改抖动。

    这条原来零覆盖。用户反馈「好像没感觉会变大」时，代码里没有任何证据
    能回答这个问题——只能靠人去量。现在不用了。
    """
    app = make_app(root, 16, "right")
    pump(root, 0.5)
    stage("弹窗放大")
    check("前置：确认框已弹出", app.dialog is not None)

    app.dialog.update_idletasks()
    w0 = app.dialog.winfo_width()
    widths = [w0]
    for _ in range(3):
        app._push_dialog()
        pump(root, 0.2)
        app.dialog.update_idletasks()
        widths.append(app.dialog.winfo_width())

    check("第一档确实变宽", widths[1] > widths[0], str(widths))
    check("三档累计至少宽 120px", widths[3] - widths[0] >= 120,
          f"{widths[0]} → {widths[3]}")
    check("到第 3 档封顶", app.dialog_grow == 3, str(app.dialog_grow))

    app._push_dialog()      # 第 4 次应走抖动，不再变大
    pump(root, 0.2)
    app.dialog.update_idletasks()
    check("第 4 次不再变大（改抖动）",
          app.dialog.winfo_width() == widths[3],
          f"{widths[3]} → {app.dialog.winfo_width()}")

    teardown(app)
    pump(root, 0.2)


def run_event_wiring(root):
    """事件层的两条接线：插电自动关窗、单击只触发一次。

    这两条原来零覆盖。审查的独立变异证实：改坏 `_close_dialog` 的调用点
    或让 `<Button-1>` 触发两次，测试全绿。

    为什么重要：
      - 「插电自动关窗」是 11 天数据里 185 次点击 / 0 次「确认已插电」的原因
        ——插上电窗口就自己关了，没人会在插着电的时候点那个按钮。
      - 「单击只触发一次」关系到日志可信度：实测有 32 秒 106 次的记录，
        如果一次按下触发多次，说谎次数会被放大几十倍。
    """
    app = make_app(root, 15, "right")
    pump(root, 0.5)
    stage("事件接线")
    check("前置：确认框已弹出", app.dialog is not None)

    # --- 1. 一次 <Button-1> 只触发一次 ---
    calls = []
    orig_claim = app._on_claim_plugged
    app._on_claim_plugged = lambda: calls.append(1)
    try:
        app.btn.event_generate("<Button-1>", x=2, y=2)
        pump(root, 0.25)
    finally:
        app._on_claim_plugged = orig_claim
    check("一次 <Button-1> 只触发一次", len(calls) == 1, f"{len(calls)} 次")

    # --- 2. 插电后确认框自动关闭（不需要点按钮）---
    # demo_pct 不为空时 _tick_once 直接造假数据、不读 read_power，
    # 必须先置空才能测真实分支。
    orig_read = bg.read_power
    orig_demo_pct = app.demo_pct
    app.demo_pct = None
    bg.read_power = lambda: {"ac": True, "pct": 15, "secs": 3600,
                             "charging": True, "has_battery": True}
    try:
        app._tick_once()
        pump(root, 0.25)
    finally:
        bg.read_power = orig_read
        app.demo_pct = orig_demo_pct
    check("插电后确认框自动关闭", app.dialog is None, str(app.dialog))

    teardown(app)
    pump(root, 0.2)


def run_esc_escape(root):
    """长按 Esc 的逃生口必须真的静音。

    这条原来零覆盖：把 `_esc_fire` 里的 `mute(30)` 改成 `pass`，
    `--self-test` 和 `selftest_ui` 都会绿（审查的独立变异 A10 证实）。

    它和 `mute()` 一样是「安全相关的调用点」——`自检规程 §4.3` 要求
    函数和调用点都测。测了函数没测调用点，等于没测。
    """
    app = make_app(root, 15, "right")
    pump(root, 0.5)
    stage("Esc 逃生口")
    check("前置：确认框已弹出", app.dialog is not None)

    app._esc_fire()
    pump(root, 0.2)
    left = app.muted_until - time.time()
    check("Esc 长按把静音推到未来（约 30 分钟）",
          left > 29 * 60, f"剩余 {left:.0f}s")
    check("Esc 长按顺手关掉确认框", app.dialog is None)

    teardown(app)
    pump(root, 0.2)


def run_visual_glyphs(root):
    """三个视觉改动的自动化断言：直接检查 canvas 图元。

    审查用 PIL 截图人工验证过（结论：画对了），但那是人工的，进不了 CI。
    这组断言能抓住「闪电不画」「书签不画」「边框不变色」这类改动——
    之前这些全是盲区，改坏了测试照样全绿。

    用尺寸区分图元：背景圆角框是整条浮条（几百 px），
    闪电只有 7×11 px，书签只有 3×12 px。
    """
    app = make_app(root, 80, "right")
    pump(root, 0.4)
    stage("视觉图元")

    def bg_polygon():
        """取面积最大的 polygon —— 那是浮条背景。"""
        best, best_area = None, -1
        for i in app.canvas.find_all():
            if app.canvas.type(i) != "polygon":
                continue
            c = app.canvas.coords(i)
            xs, ys = c[0::2], c[1::2]
            area = (max(xs) - min(xs)) * (max(ys) - min(ys))
            if area > best_area:
                best, best_area = i, area
        return best

    def small_polygons(max_w, max_h):
        """宽高都不超过阈值的 polygon（闪电）。"""
        out = []
        for i in app.canvas.find_all():
            if app.canvas.type(i) != "polygon":
                continue
            c = app.canvas.coords(i)
            xs, ys = c[0::2], c[1::2]
            if (max(xs) - min(xs)) <= app.px(max_w) and (max(ys) - min(ys)) <= app.px(max_h):
                out.append(i)
        return out

    def set_power(ac):
        app.power = {"ac": ac, "pct": 80, "secs": 3600 if ac else None,
                     "charging": ac, "has_battery": True}
        app.render_hud()
        pump(root, 0.15)

    # --- 充电态：电池内部必须有闪电 ---
    set_power(True)
    bolts = small_polygons(12, 14)
    check("充电时画了闪电", len(bolts) == 1, f"{len(bolts)} 个")

    if bolts:
        coords = app.canvas.coords(bolts[0])
        xs = coords[0::2]
        left = app.px(15)                      # 电池起始 x
        right = left + app.px(24)              # 电池宽 24
        check("闪电画在电池内部",
              left <= min(xs) and max(xs) <= right,
              f"闪电 x=[{min(xs):.0f},{max(xs):.0f}] 电池=[{left},{right}]")
        # 7 个顶点必须互不相同（100% DPI 下曾经塌缩成 6 个）
        pts = list(zip(coords[0::2], coords[1::2]))
        check("闪电 7 个顶点互不重合", len(set(pts)) == 7,
              f"{len(set(pts))} 个不同顶点")

    # --- 未充电：不画闪电 ---
    set_power(False)
    check("未充电时不画闪电", len(small_polygons(12, 14)) == 0)

    # --- 固定态：边框换色加粗 + 左侧书签 ---
    app.pinned = False
    app.render_hud()
    pump(root, 0.1)
    b0 = bg_polygon()
    out0 = app.canvas.itemcget(b0, "outline")
    w0 = str(app.canvas.itemcget(b0, "width"))

    app.pinned = True
    app.render_hud()
    pump(root, 0.1)
    b1 = bg_polygon()
    out1 = app.canvas.itemcget(b1, "outline")
    w1 = str(app.canvas.itemcget(b1, "width"))

    check("固定时边框换色", out0 != out1, f"{out0} -> {out1}")
    check("固定时边框加粗到 2", float(w1) == 2.0, f"未固定 {w0} -> 固定 {w1}")

    # 书签：x 起点 ≤ 2px、宽度 ≤ 4px 的矩形
    bookmarks = []
    for i in app.canvas.find_all():
        if app.canvas.type(i) != "rectangle":
            continue
        c = app.canvas.coords(i)
        if c[0] <= app.px(2) and (c[2] - c[0]) <= app.px(4):
            bookmarks.append(i)
    check("固定时画了书签方块", len(bookmarks) >= 1, f"{len(bookmarks)} 个")

    app.pinned = False
    teardown(app)
    pump(root, 0.2)


def run_measured_prefix(root):
    """实测兜底时必须标「实测」——否则用户以为它和系统值一样准。

    系统值是驱动算的（含负载），实测是整数百分比外推的（噪声大）。
    两者长得一样的话，用户没法判断这个数该信几分。
    """
    app = make_app(root, 80, "right")
    pump(root, 0.3)
    stage("剩余时间来源标注")

    orig = app.estimate
    try:
        app.estimate = lambda: (90.0, 96.0, "measured")
        txt = app.sub_text()
        check("实测值带「实测」前缀", txt.startswith("实测"), txt)

        app.estimate = lambda: (93.0, 93.0, "system")
        txt2 = app.sub_text()
        check("系统值不带前缀", not txt2.startswith("实测"), txt2)
        check("系统值格式是「X 小时 X 分钟」",
              "小时" in txt2 and "分钟" in txt2, txt2)

        # 估算不可信时必须直说，不能给个漂亮数字。
        # 极端情况：100% 电量 + 刚过下限的速率，外推出来「33 小时 20 分钟」。
        app.estimate = lambda: (1940.0, 2000.0, "unreliable")
        txt3 = app.sub_text()
        check("不可靠的估算显示「估算不可靠」", txt3 == "估算不可靠", txt3)
        check("不可靠时不显示具体时长", "小时" not in txt3, txt3)
        check("minutes_left 不把不可靠值外传",
              app.minutes_left() is None, str(app.minutes_left()))
    finally:
        app.estimate = orig

    teardown(app)
    pump(root, 0.2)


def run_claim_logging(root):
    """点「已插电」必须留痕——这是试用期复盘的唯一数据源。

    没有这两行日志，三天后只能知道「弹了几次框」，不知道「点了之后到底插没插」，
    也就无法回答这个工具的核心问题：提醒有没有让人真的去插电。
    """
    app = make_app(root, 15, "right")
    pump(root, 0.5)
    stage("已插电留痕")
    check("前置：确认框已弹出", app.dialog is not None)

    logs = []
    orig_log = bg.log
    orig_read = bg.read_power
    orig_demo_pct = app.demo_pct
    # **kw 必须收：log() 现在有 dedup= 关键字参数，替身签名对不上会
    # 直接 TypeError（门禁抓到的，不是我想到的）。
    bg.log = lambda m, **kw: logs.append(m)
    # demo_pct 不为空时 _on_claim_plugged 直接当「没插电」处理，
    # 走不到 read_power。这里要测真实分支，必须先置空。
    app.demo_pct = None
    try:
        # 没插电时点按钮 → 点击先记「声称已插电」，600ms 复查也失败才记「未检测到」
        bg.read_power = lambda: {"ac": False, "pct": 15, "secs": None,
                                 "charging": False, "has_battery": True}
        app._on_claim_plugged()
        pump(root, 0.9)
        check("点击本身留痕", any(m.startswith("声称已插电 pct=") for m in logs),
              str(logs))
        check("没插电时留痕",
              any("声称已插电但未检测到" in m for m in logs), str(logs))

        # 真插电 → 必须记「确认已插电」
        logs.clear()
        bg.read_power = lambda: {"ac": True, "pct": 15, "secs": None,
                                 "charging": True, "has_battery": True}
        app._on_claim_plugged()
        pump(root, 0.2)
        check("真插电时留痕", any("确认已插电" in m for m in logs), str(logs))

        # 延迟复查（失败路径）：两次都读不到，才显示「还没插上」
        logs.clear()
        app._open_dialog()
        pump(root, 0.3)
        check("前置：确认框重新打开", app.dialog is not None)
        bg.read_power = lambda: {"ac": False, "pct": 15, "secs": None,
                                 "charging": False, "has_battery": True}
        app._on_claim_plugged()
        pump(root, 0.9)
        check("两次都读不到才显示失败文案",
              "还没插上" in app.btn.cget("text"), app.btn.cget("text"))
        check("失败时确认框不关闭", app.dialog is not None)

        # 延迟复查：点下去时 Windows 还没上报 AC，600ms 后读到了 → 算成功。
        # 现场证据：29 天 188 次点击 0 次成功，最可能就是撞在这个延迟窗口里。
        logs.clear()
        seq = {"n": 0}

        def flaky():
            seq["n"] += 1
            ac = seq["n"] > 1          # 第一次没插上，复查时插上了
            return {"ac": ac, "pct": 15, "secs": None,
                    "charging": ac, "has_battery": True}

        bg.read_power = flaky
        app._on_claim_plugged()
        pump(root, 0.9)
        check("600ms 后读到 AC 算成功",
              any("延迟复查" in m for m in logs), str(logs))
        check("延迟复查成功不记失败",
              not any("未检测到" in m for m in logs), str(logs))
        check("延迟复查成功后确认框关闭", app.dialog is None)
    finally:
        bg.log = orig_log
        bg.read_power = orig_read
        app.demo_pct = orig_demo_pct

    teardown(app)
    pump(root, 0.2)


def run_tick_resilience(root):
    """tick() 里抛异常后，主循环必须还能继续跑。

    失效模式很具体：tick 最后那句 after 是循环唯一的续命动作，
    任何异常跳过它，循环就永久停止——浮条不刷新、确认框不弹、保底层不触发，
    而且没有任何提示。开机自启让进程 7×24 长期运行之后，这从理论风险变成迟早发生。
    """
    app = make_app(root, 80, "right")
    pump(root, 0.4)
    stage("tick 异常后循环仍继续")

    calls = {"n": 0}
    real = app._tick_once

    def boom():
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("注入的异常")
        return real()

    saved_poll = app.cfg["poll_seconds"]
    app.cfg["poll_seconds"] = 0.2      # 让重排来得快一点
    app._tick_once = boom
    try:
        app.tick()                      # 第一次：抛异常，由 tick 自己兜住
        check("异常没有冒到调用方", True)
        pump(root, 0.8)                 # 等 after 重排触发第二次
        check("异常后 tick 仍被再次调用", calls["n"] >= 2, f"calls={calls['n']}")
        check("循环状态仍然存活", app._alive)
    finally:
        app._tick_once = real
        app.cfg["poll_seconds"] = saved_poll

    teardown(app)
    pump(root, 0.3)

    # TclError 必须单独用一个 app：上面那个 app 还排着 after，
    # 复用会让「上一轮排的 after」冒充「TclError 分支重排了」，
    # 结果就是「把 TclError 改回 return」测试照样绿。
    app2 = make_app(root, 80, "right")
    pump(root, 0.4)
    stage("TclError 后循环仍继续")

    tcl = {"n": 0}
    real2 = app2._tick_once

    def boom_tcl():
        tcl["n"] += 1
        if tcl["n"] == 1:
            raise tk.TclError("injected transient")
        return real2()

    saved_poll2 = app2.cfg["poll_seconds"]
    app2.cfg["poll_seconds"] = 0.2
    app2._tick_once = boom_tcl
    try:
        app2.tick()
        pump(root, 0.8)
        check("瞬时 TclError 后 tick 仍被再次调用", tcl["n"] >= 2, f"calls={tcl['n']}")
    finally:
        app2._tick_once = real2
        app2.cfg["poll_seconds"] = saved_poll2

    # 连续失败够久，浮条必须承认「读不到」，而不是继续显示陈旧电量。
    # 一个还在动但已经瞎了的工具，比直接死掉更难被发现。
    app2._tick_fails = 0
    for _ in range(bg.TICK_FAIL_WARN - 1):
        app2._note_tick_failure(RuntimeError("x"))
    check("未到阈值仍显示正常文案", app2.sub_text() != "电量读取失败", app2.sub_text())
    app2._note_tick_failure(RuntimeError("x"))
    check("连续失败到阈值后改口", app2.sub_text() == "电量读取失败", app2.sub_text())
    app2._note_tick_ok()
    check("恢复后清空计数并回到正常文案",
          app2._tick_fails == 0 and app2.sub_text() != "电量读取失败", app2.sub_text())

    # 界面画不出来 ≠ 电量读不到，文案要分开。
    # 必须走真实的 tick 累加路径：直接给 _tick_tcl_fails 赋值的话，
    # 把 tick 里那句 `self._tick_tcl_fails += 1` 删掉测试照样绿。
    saved_poll3 = app2.cfg["poll_seconds"]
    app2.cfg["poll_seconds"] = 100      # 别让 after 在测试期间级联触发

    def always_tcl():
        raise tk.TclError("persistent")

    app2._tick_once = always_tcl
    app2._tick_fails = 0
    app2._tick_tcl_fails = 0
    try:
        for _ in range(bg.TICK_FAIL_WARN):
            app2.tick()
        check("连续 TclError 走真实路径后显示「界面刷新失败」",
              app2.sub_text() == "界面刷新失败", app2.sub_text())
    finally:
        app2._tick_once = real2
        app2.cfg["poll_seconds"] = saved_poll3
        app2._tick_tcl_fails = 0

    # R7：tick 成功时必须调 _note_tick_ok。这是**调用点**，不是函数本身——
    # 只测 _note_tick_ok 能清计数是不够的，把 tick 里的 else 分支删掉照样绿。
    app2._tick_fails = bg.TICK_FAIL_WARN
    app2.tick()
    check("tick 成功后失败计数归零", app2._tick_fails == 0, f"={app2._tick_fails}")

    teardown(app2)
    pump(root, 0.2)


def run_callback_error_hook(root):
    """回调异常必须能把整条命令变红（独立全项目审查 P1-2）。

    这里只验两件可静态断言的事：钩子确实记进 FAILS、root 确实挂的是它。
    不在这里真的制造一次 Tk 回调异常——那会让套件自己判失败，
    真正的端到端验证靠手工注入（改一行 selftest_ui 加一个抛异常的 after，
    跑 `python selftest_ui.py` 应当 rc=1 而不是「全部通过」）。
    """
    stage("回调异常计入失败")
    check("root 挂的是计入 FAILS 的钩子",
          root.report_callback_exception is on_callback_exception)
    before = len(FAILS)
    # 探针的堆栈必须接住，不能漏到 stdout/stderr：
    # run_all.py 的禁止词表含 "Traceback"，漏出去会让整条门禁变红
    # ——那是门禁在正常履职，不是 bug，所以测试要自己把噪音收干净。
    buf = io.StringIO()
    old_err = sys.stderr
    sys.stderr = buf
    try:
        try:
            raise RuntimeError("探针")
        except RuntimeError:
            on_callback_exception(*sys.exc_info())
    finally:
        sys.stderr = old_err
    check("回调异常计入 FAILS", len(FAILS) == before + 1, str(FAILS[before:]))
    check("回调异常仍然打印堆栈（只是被测试接住）",
          "探针" in buf.getvalue(), buf.getvalue()[:80])
    # 探针自己留下的记录要清掉，否则整条套件被自己判失败
    del FAILS[before:]


def run_demo_no_persist():
    """演示模式不能往真实 stats/config 写东西。

    之前 demo 版和正式版能双开（互斥名不同），两个进程都写同一个 stats.json，
    假电量算出来的账本会覆盖真数据。截图看一眼就把统计改掉，很难察觉。
    """
    for p in (bg.STATS_PATH, bg.CFG_PATH):
        try:
            os.remove(p)
        except OSError:
            pass

    r = tk.Tk()
    r.withdraw()
    r.report_callback_exception = lambda *a: None
    app = make_app(r, 80, "right")
    pump(r, 0.3)

    stage("演示模式不落盘")
    # 离电时长也不能被假电量累加。现在它「只是不落盘」，所以去掉守卫只脏内存；
    # 但一旦哪天 demo 开始写盘，就会重演「假数据覆盖真统计」那个 bug。
    before_days = dict(app.stats.get("days") or {})
    app.tick()
    pump(r, 0.2)
    check("tick 后没写 stats.json", not os.path.exists(bg.STATS_PATH))
    check("demo 不累加离电时长",
          (app.stats.get("days") or {}) == before_days,
          f"{(app.stats.get('days') or {})}")

    # 第三条写盘路径：拖动/单击浮条会走 _save_cfg()，它原来没有 demo 守卫
    app._save_cfg()
    check("_save_cfg 不写 config.json", not os.path.exists(bg.CFG_PATH))

    app.quit()          # 会销毁自己的 root，之后不能再 pump
    check("退出后也没写 stats.json", not os.path.exists(bg.STATS_PATH))
    check("退出后也没写 config.json", not os.path.exists(bg.CFG_PATH))


def run_sound(root):
    """提示音：确认框弹出时响一次；静音之后不再响。

    保底层那一声没有在 UI 层测——那需要把 demo 关掉再开真保底层，
    而倒计时到 0 会真的休眠这台机器。它的开关逻辑在 --self-test 里覆盖。
    """
    stage("提示音")

    del SOUNDS[:]
    app = make_app(root, 15, "right")
    pump(root, 0.5)
    check("确认框弹出时响一次", SOUNDS.count("dialog") == 1, str(SOUNDS))

    # 静音：不弹框，也就不该响
    del SOUNDS[:]
    app.mute(30)
    app.tick()
    pump(root, 0.3)
    check("静音后不再响确认音", SOUNDS == [], str(SOUNDS))

    # 关掉总开关：即使弹框也不响
    del SOUNDS[:]
    app.muted_until = 0
    app.cfg["sound_enabled"] = False
    app._close_dialog()
    app.tick()
    pump(root, 0.3)
    check("总开关关掉后不响", SOUNDS == [], str(SOUNDS))
    app.cfg["sound_enabled"] = True

    teardown(app)
    pump(root, 0.2)


def run_hibernate_failed(root):
    """休眠失败不能变成无限响铃。

    这是第二轮审查的 P1：hibernate() 返回 False 时原来什么都不做，
    下一个 tick 又满足 failsafe_win is None → 重开倒计时 → 再响一声。
    打桩 hibernate 返回 False，真机不会被休眠。
    """
    app = make_app(root, 5, "right")
    pump(root, 0.4)
    stage("休眠失败")

    app.demo = False                     # 只有非 demo 才会真的去休眠
    orig_hib = bg.hibernate
    bg.hibernate = lambda: False
    try:
        del SOUNDS[:]
        app._do_hibernate()
        pump(root, 0.2)

        check("标记为休眠失败", app._hibernate_failed is True)
        check("弹出失败提示窗", app.fail_win is not None)
        check("失败时不响铃", SOUNDS == [], str(SOUNDS))

        # 去重：重复调用不能堆出第二个窗口。去掉那个 `if self.fail_win is not None: return`
        # 之后，每来一次 tick 就多一个窗口，用户得一个个关。
        first = app.fail_win
        before = len([w for w in app.root.winfo_children()
                      if isinstance(w, tk.Toplevel)])
        app._show_hibernate_failed()
        app._show_hibernate_failed()
        pump(root, 0.2)
        after = len([w for w in app.root.winfo_children()
                     if isinstance(w, tk.Toplevel)])
        check("重复调用不新建窗口", app.fail_win is first and after == before,
              f"窗口数 {before} -> {after}")

        # 再走一遍升级逻辑：不能重开保底层，否则就是每分钟响一次
        del SOUNDS[:]
        app.level = "fail_safe"
        app.failsafe_win = None
        app._handle_escalation(time.time())
        pump(root, 0.2)
        check("失败后不再重开保底层", app.failsafe_win is None)
        check("失败后不再响保底层提示音", SOUNDS == [], str(SOUNDS))

        # ---- 独立全项目审查 P0-1：失败标志必须能被插电复位 ----
        # 旧实现只复位 _incident_flag，漏了 _hibernate_failed。后果是：
        # 一次瞬时失败之后，用户插电、系统恢复休眠能力、再拔电到 8%，
        # 倒计时也不开 —— L6 在本进程余生永久失效，而开机自启让它 7×24
        # 常驻。静音菜单还一直置灰，逃生口跟着少一个。最终是硬关机。
        orig_rp = bg.read_power
        try:
            # 约定：开保底层的用例一律把倒计时拉长，防止测试机慢时真的休眠
            app.cfg["fail_safe_countdown"] = 999
            app.demo_pct = None
            bg.read_power = lambda: {"ac": True, "pct": 5, "secs": None,
                                     "charging": True, "has_battery": True}
            app._tick_once()
            pump(root, 0.2)
            check("插电后休眠失败标志复位", app._hibernate_failed is False)
            check("插电后失败提示窗关闭", app.fail_win is None)
            check("插电后静音菜单恢复可点", app._mute_menu_state() == "normal")

            # 再拔电回到低电量，保底层必须重开倒计时
            del SOUNDS[:]
            bg.read_power = lambda: {"ac": False, "pct": 5, "secs": None,
                                     "charging": False, "has_battery": True}
            app._tick_once()
            pump(root, 0.3)
            check("插电恢复后低电量重开保底层", app.failsafe_win is not None)
            check("重开保底层会重新响铃", SOUNDS != [], str(SOUNDS))
        finally:
            bg.read_power = orig_rp
    finally:
        bg.hibernate = orig_hib
        app._close_fail_win()
        app.demo = True

    teardown(app)
    pump(root, 0.2)


def run_failsafe_sound(root):
    """保底层提示音：demo 模式下开窗口，不会真休眠（休眠在倒计时结束时）。"""
    app = make_app(root, 5, "right")
    pump(root, 0.4)
    stage("保底层提示音")

    del SOUNDS[:]
    app.cfg["fail_safe_countdown"] = 999      # 别让倒计时走到 0
    app._open_failsafe()
    pump(root, 0.2)
    check("保底层弹出时响一次", SOUNDS.count("failsafe") == 1, str(SOUNDS))

    app._close_failsafe()
    teardown(app)
    pump(root, 0.2)


def run_dialog_reset(root):
    """确认框关闭后 dialog_grow 必须归零，否则下次一弹就是放大的。"""
    app = make_app(root, 15, "right")
    pump(root, 0.4)
    stage("确认框状态重置")

    check("初始已弹框", app.dialog is not None)
    app.dialog_grow = 2
    app._close_dialog()
    pump(root, 0.2)
    check("关闭后 dialog_grow 归零", app.dialog_grow == 0, f"grow={app.dialog_grow}")

    teardown(app)
    pump(root, 0.2)


def run_geometry_clamp(root):
    """位置钳制与 min_w 保底：算出来的坐标不能是负数。"""
    app = make_app(root, 80, "right")
    pump(root, 0.4)
    stage("位置钳制")

    sw = app.hud.winfo_screenwidth()
    app.dock_edge = "right"
    app.collapsed = False
    app.hud_w = sw + app.px(500)          # 比屏幕还宽 → 右贴边会算出负坐标
    app._sync_geometry()
    check("坐标不为负", app.hud_x >= 0, f"x={app.hud_x}")

    app.hud_w = app.px(300)
    app._sync_geometry()
    check("正常宽度仍贴右边", app.hud_x + app.hud_w == sw,
          f"x={app.hud_x} w={app.hud_w} sw={sw}")

    # _fit 的 min_w 保底
    win = tk.Toplevel(root)
    wrap = tk.Frame(win, width=10, height=10)
    wrap.pack()
    win.update_idletasks()
    got = {}
    orig_center = app._center
    app._center = lambda w, ww, hh: got.update(w=ww, h=hh)
    app._fit(win, wrap, app.px(4), app.px(4), min_w=app.px(400))
    app._center = orig_center
    check("_fit 的 min_w 生效", got.get("w", 0) >= app.px(400),
          f"got={got.get('w')} min={app.px(400)}")
    win.destroy()

    teardown(app)
    pump(root, 0.2)


def _labels(widget):
    """递归收集所有 Label 的文本，用来断言窗口里到底显示了什么。"""
    out = []
    for ch in widget.winfo_children():
        try:
            if ch.winfo_class() == "Label":
                out.append(ch.cget("text"))
        except tk.TclError:
            pass
        out.extend(_labels(ch))
    return out


def run_ledger(root):
    """账本窗口要能显示「离电时长」的周对比——只算钱是不够的。"""
    app = make_app(root, 80, "right")
    pump(root, 0.3)
    stage("账本窗口")

    app.stats["days"] = {str(bg.date.today()): 7200}
    app.open_ledger()
    pump(root, 0.3)
    texts = _labels(app.ledger_win)
    check("账本显示本周离电", any("本周" in t for t in texts), str(texts[:8]))
    check("账本显示上周离电", any("上周" in t for t in texts), str(texts[:8]))
    check("账本显示 2 小时", any("2 小时" in t for t in texts), str(texts))

    if app.ledger_win is not None:
        app.ledger_win.destroy()
        app.ledger_win = None
    teardown(app)
    pump(root, 0.2)


def main():
    # 统一走 isolated_data：4 个路径一次重定向，退出时清理。
    # 各写一套是上一轮 P0 的成因——漏一个（比如 CFG_PATH）就等于没隔离，
    # 而漏掉的那次恰好覆盖了用户真实账本。
    with bg.isolated_data("bg-test-") as tmp:
        return _main_body(tmp)


def _main_body(tmp):

    # 测试期间不要真的响（会打断人，也会拖慢）
    bg.play_alert = lambda k: SOUNDS.append(k) or True

    print("=" * 60)
    print("界面冒烟测试")
    print(f"临时数据目录：{tmp}")
    print("=" * 60)

    root = tk.Tk()
    root.withdraw()
    root.report_callback_exception = on_callback_exception

    run(root, 80, "right")
    run(root, 80, "left")
    # 25% 在 collapse_lock_below(30) 以下、又高于弹框阈值(20)：
    # 这样才真正测到"低于锁定阈值不许收起"，而不是被对话框挡住
    run(root, 25, "right", expect_collapse=False)
    # 边界：正好等于阈值时必须拒绝收起。原来只测 80/25，
    # 把 `>` 改成 `>=` 两边都仍然通过。
    run(root, 31, "right", expect_collapse=True)
    run(root, 30, "right", expect_collapse=False)
    run_desktop(root)
    run_hover(root)
    run_fit(root)
    run_slide_frames(root)
    run_force_expand(root)
    run_sound(root)
    run_failsafe_sound(root)
    run_dialog_reset(root)
    run_geometry_clamp(root)
    run_ledger(root)
    run_hibernate_failed(root)
    run_escalation_l3(root)
    run_hover_loop(root)
    run_esc_timer(root)
    run_thresholds_dialog(root)
    run_threshold_reconcile(root)
    run_dialog_grow(root)
    run_event_wiring(root)
    run_esc_escape(root)
    run_visual_glyphs(root)
    run_measured_prefix(root)
    run_claim_logging(root)
    run_tick_resilience(root)
    run_callback_error_hook(root)
    run_demo_no_persist()

    root.destroy()

    print()
    print("=" * 60)
    # 覆盖汇总：让「半途夭折」和「全跑完但有 1 项失败」在输出里可区分。
    # 只打分组名不校验条数时，少跑一组和全跑完长得一样。
    print(f"已执行 {len(STAGES)} 个阶段")
    if FAILS:
        print(f"失败 {len(FAILS)} 项：{', '.join(FAILS)}")
        sys.exit(1)
    print("全部通过")
    sys.exit(0)


if __name__ == "__main__":
    main()
