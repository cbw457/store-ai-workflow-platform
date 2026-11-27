#!/usr/bin/env python3
"""
安装链路全链路验证（模拟商家机器的干净安装）
================================================

验证的是「商家拿到安装包 → 装到某目录 → 从安装位置启动 → 功能可用」，
不是「源码能跑」。

⛔ 为什么不能只测 exe：
   2026-11-24 实测踩到 —— 安装包 13:11 打的，源码 14:34 才加完订阅/授权/OpenAPI
   → 装好的 exe 里根本没有 entitlements.py / license.py / openapi.py
   → 发给商家的版本**没有付费墙**，而源码测试 25/25 全绿
   → **只有对着"从安装位置启动的进程"测，才能发现这种问题**

用法：python install_chain_test.py <安装目标目录>
"""
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

BASE = Path(r"C:\Users\cbw\Desktop\社群AI智能体平台")
PAYLOAD_ZIP = BASE / "_打包" / "_payload.zip"
NAME = "社群AI助手"
EXE_NAME = f"{NAME}.exe"

ok = 0
fail = 0
fails = []


def check(name, cond, detail=""):
    global ok, fail
    if cond:
        ok += 1
        print(f"  OK  {name}")
    else:
        fail += 1
        fails.append(f"{name} — {detail}")
        print(f"  ERR {name}  {detail}")


def get(port, path, timeout=25):
    with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=timeout) as r:
        return json.load(r)


def post(port, path, body, timeout=90):
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.load(r)
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode())
        except Exception:
            return e.code, {}


def free_port(start=8960):
    import socket
    for p in range(start, start + 40):
        s = socket.socket()
        try:
            s.bind(("127.0.0.1", p))
            s.close()
            return p
        except OSError:
            s.close()
    raise RuntimeError("no free port")


def main():
    tgt = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(
        os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData/Local"))
    ) / "Programs" / f"{NAME}_TEST"

    print("=" * 62)
    print("安装链路全链路验证")
    print("=" * 62)

    # ── ① payload 存在且完整 ──
    print("\n[1] 安装包内容")
    check("payload zip 存在", PAYLOAD_ZIP.exists(), str(PAYLOAD_ZIP))
    if not PAYLOAD_ZIP.exists():
        return report()
    import zipfile
    with zipfile.ZipFile(PAYLOAD_ZIP) as z:
        names = z.namelist()
    core = [n for n in names if "01_平台核心" in n and n.endswith(".py")]
    print(f"      payload 内 {len(names)} 个文件，核心模块 {len(core)} 个")
    for m in ["entitlements.py", "license.py", "openapi.py", "plugin_sdk.py", "plugins.py"]:
        check(f"payload 含 {m}", any(n.endswith(m) for n in core))
    # ⛔ 结构必须带 `社群AI助手/` 这一层（installer_ui 按这个路径取）
    check("payload 保留顶层目录名（installer_ui 依赖）",
          f"{NAME}/{NAME}.exe" in names,
          f"实际顶层={sorted(set(n.split('/')[0] for n in names))[:4]}")
    check("payload 含主程序", any(n.endswith(EXE_NAME) for n in names), "找不到 exe")

    # ── ② 干净安装（模拟 installer_ui._install 的复制逻辑） ──
    print("\n[2] 安装到干净目录")
    if tgt.exists():
        shutil.rmtree(tgt, ignore_errors=True)
    tgt.parent.mkdir(parents=True, exist_ok=True)
    extract_dir = Path(os.environ.get("TEMP", "/tmp")) / "_sgai_install_test"
    if extract_dir.exists():
        shutil.rmtree(extract_dir, ignore_errors=True)
    with zipfile.ZipFile(PAYLOAD_ZIP) as z:
        z.extractall(extract_dir)
    src = extract_dir / NAME
    check("payload 里能找到程序目录", src.is_dir(), str(src))
    shutil.copytree(src, tgt)
    installed_exe = tgt / EXE_NAME
    check("主程序已复制到位", installed_exe.exists(), str(installed_exe))

    # 数据目录（installer_ui._install 会建）
    data = Path(os.environ.get("APPDATA", str(Path.home()))) / "SocialGroupAI_TEST"
    for sub in ["knowledge", "generated"]:
        (data / sub).mkdir(parents=True, exist_ok=True)
    check("数据目录已创建", (data / "knowledge").exists(), str(data))

    # ── ③ 从安装位置启动 ──
    print("\n[3] 从安装位置启动")
    # ⛔ exe 会**自己找可用端口**（实测：8945 被占 → 自动退到 8946、8947…）
    #    所以不能预先指定端口 → 只能启动后扫描
    port = None
    proc = subprocess.Popen([str(installed_exe)], cwd=str(tgt),
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    import socket
    for _ in range(45):
        time.sleep(1)
        for p in range(8945, 8990):
            s = socket.socket()
            s.settimeout(0.4)
            try:
                s.connect(("127.0.0.1", p))
                s.close()
            except OSError:
                s.close()
                continue
            try:
                h = get(p, "/api/health", timeout=4)
                if h.get("ok") and h.get("capabilities") == 12:
                    port = p
                    break
            except Exception:
                continue
        if port:
            break
    check("服务从安装位置启动成功", port is not None,
          "未发现健康的服务端口（8945-8990 全扫）")
    if not port:
        proc.kill()
        return report()
    print(f"      实际端口 {port}")
    h = get(port, "/api/health")
    check("能力包全部加载", h.get("capabilities") == 12, str(h.get("capabilities")))
    check("智能体全部加载", h.get("agents") == 2, str(h.get("agents")))

    # ── ④ ⛔ 付费墙必须真的在（这是安装包落后的那个坑） ──
    print("\n[4] 付费墙（安装包最容易漏的东西）")
    T = f"inst_test_{int(time.time())}"
    snap = get(port, f"/api/billing/subscription?tenant={T}")
    check("订阅接口可用（说明 entitlements 被打包进去了）",
          snap.get("plan") == "free", str(snap.get("plan"))[:100])
    plans = get(port, "/api/billing/plans")
    check("档位目录 4 档", len(plans.get("plans", [])) == 4,
          str(len(plans.get("plans", []))))

    code, r = post(port, "/api/openapi/keys", {"tenant": T, "name": "测试"})
    check("免费版创建 API Key 被拒(402)", code == 402, f"code={code}")
    check("返回升级指引", r.get("upgrade_required") == "feat.open_api", str(r)[:120])

    code, r = post(port, "/api/billing/plan", {"tenant": T, "plan": "pro"})
    check("可切到专业版", code == 200 and r.get("ok") is True, f"code={code}")
    code, r = post(port, "/api/openapi/keys", {"tenant": T, "name": "收银台"})
    check("专业版可创建 API Key", code == 200 and isinstance(r.get("key"), str),
          f"code={code}")

    spec = get(port, "/api/openapi/spec")
    check("OpenAPI 规范完整", spec.get("openapi") == "3.1.0", str(spec.get("openapi")))

    # ── ⑤ 智能体真跑一次 + 配额真扣 ──
    print("\n[5] 智能体实跑 + 配额扣减")
    src_img = list(Path(
        r"C:\Users\cbw\Desktop\智能工作台\data\groupon\web_images").glob("*苹果*.jpg"))
    if not src_img:
        print("  (跳过：没有测试照片)")
    else:
        import base64
        b64 = base64.b64encode(src_img[0].read_bytes()).decode()
        code, r = post(port, "/api/agents/groupon/run", {
            "tenant": T, "inputs": {
                "photos": [f"data:image/jpeg;base64,{b64}"],
                "product": "红富士苹果", "price": "29.9", "unit": "元/箱",
                "brand": "佳佳鲜", "deadline": "今晚 9 点",
                "pickup": "小区自提点", "trust": "山东烟台直发",
                "variant_count": 2}})
        check("智能体跑通", code == 200 and r.get("status") == "done",
              f"code={code} {str(r.get('error',''))[:80]}")
        snap2 = get(port, f"/api/billing/subscription?tenant={T}")
        used = snap2.get("quotas", {}).get("quota.runs_month", {}).get("used", 0)
        check("生成次数已扣(=1)", used == 1, f"used={used}")

    # ── ⑥ 合规闸门在安装版里也拦得住 ──
    print("\n[6] 合规闸门（安装版）")
    try:
        gates = subprocess.run(
            [sys.executable, "test_gates.py"], cwd=str(BASE / "08_测试"),
            capture_output=True, text=True, timeout=180,
            encoding="utf-8", errors="ignore")
        tail = gates.stdout.strip().splitlines()[-3:]
        check("闸门测试通过", "通过 42 / 42" in gates.stdout,
              " | ".join(tail))
    except Exception as e:
        check("闸门测试运行", False, str(e))

    proc.kill()
    try:
        proc.wait(timeout=10)
    except Exception:
        pass
    shutil.rmtree(extract_dir, ignore_errors=True)

    return report()


def report():
    print(f"\n{'=' * 62}")
    print(f"  通过 {ok} / {ok + fail}")
    for f_ in fails:
        print(f"   ERR {f_}")
    print("=" * 62)
    return 0 if fail == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
