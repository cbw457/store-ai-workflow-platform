"""
exe 打包产物端到端验证
======================

⛔ **"打包成功" ≠ "能用"** —— 这是 2026-11-24 实测踩到的核心教训
   第一次打包：exe 成功生成，但一运行就 `ModuleNotFoundError: sqlite3`
   第二次打包：加了 hidden-import，但没测 → 不知道静态资源能不能读到
   第三次：必须真的从 exe 里跑一次完整业务（出海报）

所以这个脚本专门做一件事：**对着已经启动的 exe，打一遍完整业务链路**。

用法：
    python _exe_e2e.py [端口]
"""
import base64
import json
import pathlib
import sys
import urllib.request

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8945
BASE = f"http://127.0.0.1:{PORT}"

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


def main():
    print(f"=== exe 端到端验证（端口 {PORT}）===\n")

    # ① 健康检查
    print("[1] 服务健康")
    h = json.load(urllib.request.urlopen(f"{BASE}/api/health", timeout=15))
    check("exe 服务在线", h.get("ok") is True, str(h))
    check("智能体已装载", h.get("agents", 0) >= 2, f"agents={h.get('agents')}")
    check("能力包已装载", h.get("capabilities", 0) >= 12,
          f"caps={h.get('capabilities')}")

    # ② 静态资源
    print("\n[2] 静态资源（exe 内的 --add-data 是否生效）")
    for path, min_size in [("/", 5000), ("/static/app.css", 5000),
                            ("/static/app.js", 5000)]:
        try:
            r = urllib.request.urlopen(f"{BASE}{path}", timeout=15)
            data = r.read()
            check(f"{path} 可读（{len(data)} 字节）",
                  r.status == 200 and len(data) >= min_size,
                  f"status={r.status} size={len(data)}")
        except Exception as e:
            check(f"{path} 可读", False, f"{type(e).__name__}: {e}")

    # ③ 闸门目录
    print("\n[3] 合规闸门")
    g = json.load(urllib.request.urlopen(f"{BASE}/api/gates", timeout=15))
    check(f"闸门已装载（{len(g['gates'])} 条）", len(g["gates"]) >= 10,
          f"count={len(g['gates'])}")

    # ④ 完整业务链路
    print("\n[4] 完整业务（base64 上传 → 文案 → 海报 → 合规）")
    src = list(pathlib.Path(
        r"C:\Users\cbw\Desktop\智能工作台\data\groupon\web_images"
    ).glob("*苹果*.jpg"))
    if not src:
        print("  (跳过：没找到测试照片)")
        return 1
    b64 = base64.b64encode(src[0].read_bytes()).decode()
    body = {"tenant": "exe_test", "inputs": {
        "photos": [f"data:image/jpeg;base64,{b64}"],
        "product": "红富士苹果", "price": "29.9", "unit": "元/箱",
        "brand": "佳佳鲜", "deadline": "今晚 9 点",
        "pickup": "小区自提点", "trust": "山东烟台栖霞直发,坏果包赔",
        "origin": "山东烟台栖霞", "variant_count": 3}}
    req = urllib.request.Request(
        f"{BASE}/api/agents/groupon/run",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"}, method="POST")
    d = json.load(urllib.request.urlopen(req, timeout=300))

    check("运行成功", d["status"] == "done",
          f"status={d['status']} err={d.get('error')}")
    steps = [(s["step_id"], s["ok"]) for s in d.get("steps", [])]
    check("全部环节成功", all(ok_ for _, ok_ in steps), str(steps))

    o = d.get("outputs") or {}
    variants = o.get("copy_variants") or []
    check("产出文案变体", len(variants) >= 3, f"count={len(variants)}")
    check("变体互不相同",
          len({v.get("dim_key") for v in variants}) == len(variants))

    poster = o.get("poster") or {}
    png = poster.get("png") or ""
    check("产出海报", bool(png), "no png")
    if png:
        p = pathlib.Path(png)
        check("海报文件存在", p.exists(), png)
        if p.exists():
            check("海报非空（>10KB）", p.stat().st_size > 10000,
                  f"size={p.stat().st_size}")
            # ⛔ 关键：exe 生成的 PNG 必须是**真图**（有尺寸）
            try:
                from PIL import Image
                with Image.open(p) as im:
                    check("海报是有效图片",
                          im.size[0] == 1080 and im.size[1] == 1600,
                          f"size={im.size}")
            except Exception as e:
                check("海报是有效图片", False, f"{type(e).__name__}: {e}")

    rep = o.get("compliance_report") or {}
    check("产出合规报告", bool(rep.get("text")))
    check("正常文案通过合规", rep.get("passed") is True,
          f"blocks={rep.get('block_count')}")

    # ⑤ 台账（sqlite3 能不能在 exe 里用）
    print("\n[5] 台账与知识库（sqlite3 在 exe 里）")
    runs = json.load(urllib.request.urlopen(
        f"{BASE}/api/runs?tenant=exe_test", timeout=15))
    check("台账可写可读", len(runs.get("runs", [])) >= 1,
          f"count={len(runs.get('runs', []))}")

    doc = json.load(urllib.request.urlopen(
        f"{BASE}/api/knowledge/docs?tenant=exe_test", timeout=15))
    check("知识库可读", isinstance(doc.get("docs"), list))

    # ⑥ 违规必须被拦
    print("\n[6] 违规内容必须被拦")
    bad = dict(body)
    bad["inputs"] = dict(body["inputs"])
    bad["inputs"]["product"] = "全网最低价苹果 国家级认证"
    req2 = urllib.request.Request(
        f"{BASE}/api/agents/groupon/run",
        data=json.dumps(bad).encode(),
        headers={"Content-Type": "application/json"}, method="POST")
    d2 = json.load(urllib.request.urlopen(req2, timeout=300))
    check("违规 → blocked", d2["status"] == "blocked", f"status={d2['status']}")

    print(f"\n{'='*50}")
    print(f"  通过 {ok} / {ok+fail}")
    for f in fails:
        print(f"   ERR {f}")
    print(f"{'='*50}")
    return 0 if fail == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
