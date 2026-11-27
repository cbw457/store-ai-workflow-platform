"""
免费生图通道端到端验证（从安装好的 exe 打）
==============================================

⛔ 这个测试专门验「商家零成本路径」：
   商家不填任何 API Key → 走 Pollinations 免费通道 → 出带背景图的海报

⛔ 为什么要单独测（而不是塞进 _exe_e2e.py）：
   免费通道有 45 秒限速 + 约 1/3 概率瞬时 402 → 耗时和普通用例完全不同
   → 混在一起会掩盖"到底哪一步失败"

⚠️ 免费通道会自动重试最多 5 次 → 这个测试可能要跑 30–60 秒
"""

import base64
import json
import pathlib
import sys
import time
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
    print(f"=== 免费生图通道验证（端口 {PORT}）===\n")

    h = json.load(urllib.request.urlopen(f"{BASE}/api/health", timeout=15))
    check("exe 服务在线", h.get("ok") is True)

    # ① 通道信息卡：免费通道必须显示为可用
    print("\n[1] 生图通道状态")
    try:
        st = json.load(urllib.request.urlopen(f"{BASE}/api/settings", timeout=15))
        chans = st.get("channels") or []
        ids = [c.get("id") for c in chans]
        check("通道列表含 pollinations", "pollinations" in ids, f"ids={ids}")
        poll = next((c for c in chans if c.get("id") == "pollinations"), None)
        check("免费通道标记为可用", bool(poll and poll.get("available")),
              str(poll))
        check("免费通道标注 0 元",
              bool(poll and "0 元" in str(poll.get("price"))),
              str(poll.get("price") if poll else None))
    except Exception as e:
        check("通道状态可读", False, f"{type(e).__name__}: {e}")

    # ② 完整链路：出图
    print("\n[2] 完整链路（不填任何 key → 应走免费通道）")
    src = list(pathlib.Path(
        r"C:\Users\cbw\Desktop\智能工作台\data\groupon\web_images"
    ).glob("*苹果*.jpg"))
    if not src:
        print("  (跳过：没找到测试照片)")
        return 1
    b64 = base64.b64encode(src[0].read_bytes()).decode()
    body = {"tenant": "free_test", "inputs": {
        "photos": [f"data:image/jpeg;base64,{b64}"],
        "product": "红富士苹果", "price": "29.9", "unit": "元/箱",
        "brand": "佳佳鲜", "deadline": "今晚 9 点",
        "pickup": "小区自提点", "trust": "山东烟台栖霞直发,坏果包赔",
        "origin": "山东烟台栖霞", "variant_count": 3,
        "bg_style": "clean_table"}}
    req = urllib.request.Request(
        f"{BASE}/api/agents/groupon/run",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"}, method="POST")
    t0 = time.time()
    d = json.load(urllib.request.urlopen(req, timeout=300))
    el = round(time.time() - t0, 1)

    check("运行成功", d["status"] == "done", f"status={d['status']} {d.get('error')}")
    print(f"       耗时 {el}s")
    o = d.get("outputs") or {}

    # ③ 免费通道真的出图了
    print("\n[3] 免费通道出图")
    bg_meta = o.get("bg_meta") or {}
    backend = bg_meta.get("backend")
    check("bg_meta 有输出（不�� None）", bool(bg_meta), f"bg_meta={bg_meta}")
    check("后端是 pollinations", backend == "pollinations", f"backend={backend}")
    check("成本为 0", d.get("cost_yuan") == 0, f"cost={d.get('cost_yuan')}")

    bg_path = o.get("bg_image")
    check("背景图已生成", bool(bg_path), "no bg_image")
    if bg_path:
        p = pathlib.Path(bg_path)
        check("背景图文件存在", p.exists(), bg_path)
        if p.exists():
            check("背景图非空（>10KB）", p.stat().st_size > 10000,
                  f"size={p.stat().st_size}")
            try:
                from PIL import Image
                with Image.open(p) as im:
                    check("背景图是有效图片", im.size[0] > 0, f"size={im.size}")
            except Exception as e:
                check("背景图是有效图片", False, f"{type(e).__name__}: {e}")

    # ④ 海报用上了背景图
    print("\n[4] 海报")
    poster = o.get("poster") or {}
    png = poster.get("png")
    check("海报已生成", bool(png), "no png")
    if png:
        p = pathlib.Path(png)
        check("海报文件存在", p.exists(), png)
        if p.exists():
            check("海报非空（>50KB，说明背景图层进去了）",
                  p.stat().st_size > 50000, f"size={p.stat().st_size}")
            try:
                from PIL import Image
                with Image.open(p) as im:
                    check("海报是有效图片",
                          im.size[0] == 1080 and im.size[1] == 1600,
                          f"size={im.size}")
            except Exception as e:
                check("海报是有效图片", False, f"{type(e).__name__}: {e}")

    # ⑤ facts 里的关键字段没丢（2026-11-24 修的 bug）
    print("\n[5] 事实底座字段（防止 footer 丢内容）")
    f = o.get("facts") or {}
    check("deadline 有值", bool(f.get("deadline")), repr(f.get("deadline")))
    check("pickup 有值", bool(f.get("pickup")), repr(f.get("pickup")))
    check("trust 有值", bool(f.get("trust")), repr(f.get("trust")))

    # ⑥ 合规
    print("\n[6] 合规")
    rep = o.get("compliance_report") or {}
    check("合规报告已生成", bool(rep.get("text")))
    check("正常文案通过", rep.get("passed") is True)

    print(f"\n{'='*52}")
    print(f"  通过 {ok} / {ok+fail}")
    for f_ in fails:
        print(f"   ERR {f_}")
    print(f"{'='*52}")
    return 0 if fail == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
