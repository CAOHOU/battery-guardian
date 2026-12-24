# -*- coding: utf-8 -*-
"""统一验收入口：串行跑完全部门禁，只有一套退出码语义。

**为什么要有这个**：原来 8 条命令靠人手动按顺序跑、肉眼判断末行。
于是「打印了跳过但 rc=0」这种假绿能活两轮——因为没人把退出码当回事。

现在：任一条 rc≠0、或输出里出现禁止词（跳过/SKIP/Traceback/语法错误），
整条门禁就红。跑完还要验两件事：
  1. 源码被变异脚本完整还原（sha + 行数）
  2. 真实 data/ 一个字节都没变（逐文件 hash）

用法:
    python run_all.py                    # 全部（约 6 分钟；3 个变异脚本并行）
    python run_all.py --skip-mutations   # 只跑前 5 条（约 1.5 分钟）
    python run_all.py --serial           # 变异脚本改回串行（排查并行问题时用）
"""
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
PY = sys.executable
SRC = os.path.join(HERE, "battery_guardian.py")
EXE = os.path.join(HERE, "dist", "BatteryGuardian.exe")
BAD_WORDS = ("跳过", "SKIP", "Traceback", "SyntaxError", "ModuleNotFoundError")


def sha(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def real_data_dir():
    """真实数据目录，必须用产品自己的选址逻辑。

    原来这里是 `os.environ.get("LOCALAPPDATA", "")` 自己拼路径。
    独立全项目审查 P1-3 指出后果：环境里没有 LOCALAPPDATA 时（CI、精简
    shell、服务账户），拼出来是相对路径 `BatteryGuardian/data`，目录不存在
    → data_snapshot() 返回 None → `safe = (before is None or ...)` 为真
    → 门禁打印「PASS 真实 data/ 未变 无该目录」并 rc=0。
    也就是说这条判据在那种环境里**根本没执行**，却计入通过。
    而产品自己的 `_app_data_root()` 会回退到 USERPROFILE\\AppData\\Local，
    能找到真实目录——同一个坑 selftest_verify.py 早就踩过并改掉了。
    """
    sys.path.insert(0, HERE)
    from battery_guardian import _app_data_root
    return os.path.join(_app_data_root(), "BatteryGuardian", "data")


def data_snapshot():
    p = real_data_dir()
    if not os.path.isdir(p):
        return None
    return {n: sha(os.path.join(p, n))
            for n in sorted(os.listdir(p))
            if os.path.isfile(os.path.join(p, n))}


def commands(skip_mut):
    """前 5 条串行命令。变异脚本不走这里——它们要并行跑在各自副本里。"""
    return [
        ("源码自检", [PY, SRC, "--self-test"], 120),
        ("数据隔离回归", [PY, os.path.join(HERE, "selftest_isolation.py")], 300),
        ("界面冒烟", [PY, os.path.join(HERE, "selftest_ui.py")], 300),
        ("布局矩阵", [PY, os.path.join(HERE, "selftest_layout.py")], 300),
        ("打包数据安全", [PY, os.path.join(HERE, "selftest_verify.py")], 300),
    ]


def _run(name, cmd, cwd, timeout):
    """跑一条命令，返回统一的结果元组。"""
    t0 = time.time()
    # 子进程一律 UTF-8：产品模块 import 时会 reconfigure stdout，但
    # selftest_isolation / 变异脚本不 import 产品，中文 Windows 上它们
    # 按 cp936 输出——父进程按 utf-8 解会全丢（专家评审 L-5）。
    env = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
    try:
        p = subprocess.run(cmd, cwd=cwd, capture_output=True, timeout=timeout, env=env)
        out = (p.stdout + p.stderr).decode("utf-8", "replace")
        rc = p.returncode
        note = out.strip().splitlines()[-1][:60] if out.strip() else ""
    except subprocess.TimeoutExpired:
        rc, out, note = 1, "", f"超时 {timeout}s"
    except OSError as e:
        rc, out, note = 1, "", f"启动失败: {e}"
    bad = [w for w in BAD_WORDS if w in out]
    ok = (rc == 0 and not bad)
    why = []
    if rc != 0:
        why.append(f"rc={rc}")
    if bad:
        why.append(f"输出含禁止词 {bad}" + ("（疑似假绿）" if rc == 0 else ""))
    detail = f"{note}" + (f"  ← {'; '.join(why)}" if why else "")
    return name, ok, rc, time.time() - t0, detail


def _copy_for_round(dst):
    """给某个变异轮次准备独立副本。

    变异脚本会**原地**改坏 battery_guardian.py 再在 finally 里改回来。
    三个脚本并行跑同一份源码会互相把对方的变异覆盖掉（结果不可信），
    所以每个轮次各拿一份副本，改的是副本。
    """
    os.makedirs(os.path.join(dst, "tests", "mutations"), exist_ok=True)
    for f in ("battery_guardian.py", "selftest_ui.py"):
        shutil.copy2(os.path.join(HERE, f), os.path.join(dst, f))
    for r in (2, 3, 4):
        fn = f"_mutcheck_round{r}.py"
        shutil.copy2(os.path.join(HERE, "tests", "mutations", fn),
                     os.path.join(dst, "tests", "mutations", fn))
    assets = os.path.join(HERE, "assets")
    if os.path.isdir(assets):
        shutil.copytree(assets, os.path.join(dst, "assets"))


def _run_round_in_copy(round_no, timeout=900):
    tmp = tempfile.mkdtemp(prefix=f"bg-mut{round_no}-")
    try:
        _copy_for_round(tmp)
        cmd = [PY, os.path.join(tmp, "tests", "mutations",
                                f"_mutcheck_round{round_no}.py")]
        return _run(f"变异 round{round_no}", cmd, tmp, timeout)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def app_running():
    """是否已有实例在跑。用产品自己的互斥量名判断，比查进程名可靠。

    为什么必须先查：程序在放电时每 20 秒重写一次 stats.json，
    「真实 data/ 未变」这条判据**不可能通过**。不先拦，
    用户会看到一条红杠，然后去怀疑代码——而真正的原因是他正开着程序。
    """
    try:
        import ctypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        h = k32.CreateMutexW(None, False, "Local\\BatteryGuardian.SingleInstance")
        err = ctypes.get_last_error()
        if not h:
            return False
        k32.CloseHandle(h)
        return err == 183          # ERROR_ALREADY_EXISTS
    except Exception:
        return False


def main():
    skip_mut = "--skip-mutations" in sys.argv
    allow_no_data = "--allow-no-data-dir" in sys.argv

    if app_running():
        print("=" * 70)
        print("门禁拒绝执行：检测到正在运行的 BatteryGuardian 实例。")
        print()
        print("原因：程序在放电时每 20 秒重写一次 stats.json，")
        print("      「真实 data/ 未变」这条判据会永远判红——那不是代码问题。")
        print("      另外打包校验要启动 exe，会被单实例锁挡住。")
        print()
        print("处理：托盘右键退出程序，再跑一次。")
        print("=" * 70)
        return 4
    src_before = sha(SRC)
    lines_before = len(open(SRC, encoding="utf-8").readlines())
    data_before = data_snapshot()
    results = []

    print("=" * 70)
    print("battery-guardian 验收入口")
    print("=" * 70)
    def emit(res):
        name, ok, rc, dt, detail = res
        results.append((name, ok, rc, dt, detail))
        print(f"  {'PASS' if ok else 'FAIL'}  {name:16s} rc={rc:3d} "
              f"{dt:5.1f}s  {detail[:120]}")

    for name, cmd, timeout in commands(skip_mut):
        emit(_run(name, cmd, HERE, timeout))

    if not skip_mut:
        # 三个变异脚本互相独立，各改各的副本 → 并行。
        # 实测串行约 11 分钟、并行约 4 分钟（本机 14 核）。
        if "--serial" in sys.argv:
            for r in (2, 3, 4):
                emit(_run_round_in_copy(r))
        else:
            from concurrent.futures import ThreadPoolExecutor
            with ThreadPoolExecutor(max_workers=3) as ex:
                futs = [ex.submit(_run_round_in_copy, r) for r in (2, 3, 4)]
                for f in futs:
                    emit(f.result())

    # 源码必须被变异脚本完整还原
    src_after = sha(SRC)
    lines_after = len(open(SRC, encoding="utf-8").readlines())
    restored = (src_after == src_before and lines_after == lines_before)
    print(f"  {'PASS' if restored else 'FAIL'}  源码已还原        "
          f"sha={src_before[:8]}→{src_after[:8]} 行数={lines_before}→{lines_after}")

    # 真实数据目录不能被任何一条命令改写。
    # 三种情况分开判，别用一个 `or` 把「没查」混成「通过」：
    #   1. 前后都不存在        → 全新机器，判据无法执行（默认判红，可显式豁免）
    #   2. 跑之前不存在、跑之后出现 → 有命令在写真实目录，直接红
    #   3. 都存在              → 逐文件 hash 比对
    data_after = data_snapshot()
    if data_before is None and data_after is None:
        if allow_no_data:
            safe = True
            data_note = "目录不存在（已用 --allow-no-data-dir 豁免）"
        else:
            safe = False
            data_note = "目录不存在，判据未执行（全新机器可加 --allow-no-data-dir）"
    elif data_before is None:
        safe = False
        data_note = (f"跑之前不存在，跑之后出现 {len(data_after)} 个文件"
                     f" —— 有命令在写真实目录")
    else:
        safe = (data_before == data_after)
        data_note = "逐文件 hash 一致" if safe else "内容发生变化"
    print(f"  {'PASS' if safe else 'FAIL'}  真实 data/ 未变    {data_note}")

    print("=" * 70)
    all_ok = all(r[1] for r in results) and restored and safe
    print("门禁通过" if all_ok else "门禁失败（任一 FAIL 即不放行）")
    print("=" * 70)
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
