"""
商业化 API 端到端测试
======================

⛔ 为什么必须单独测（2026-11-24 实测踩到）
──────────────────────────────────────────
商业化接口最坑的失败模式：
  · **端口串台** —— 多个旧 server.py 进程抢 8945 → 请求打到旧进程
    → 旧进程没有新代码 → 明明升了 pro 却说"没权限"
    → 症状完全无法解释（换个 tenant 就好了）
  · **付费墙只在 UI 生效** —— 后端没拦 → 直接调 API 绕过
  · **配额不累加** —— 同秒多次调用覆盖同一个桶 → 上限形同虚设

所以这个测试：
  ① **先确认服务是最新进程**（比对 /api/health 的 uptime）
  ② **免费版必须被 402 拦住**
  ③ **升档后必须放行**
  ④ **配额必须真扣**
"""

import base64
import json
import pathlib
import sys
import time
import urllib.error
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


def get(path):
    return json.load(urllib.request.urlopen(f"{BASE}{path}", timeout=20))


def post(path, body):
    req = urllib.request.Request(
        f"{BASE}{path}", data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"}, method="POST")
    try:
        r = urllib.request.urlopen(req, timeout=60)
        return r.status, json.load(r)
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode())
        except Exception:
            return e.code, {}


def main():
    print(f"=== 商业化 API 测试（端口 {PORT}）===\n")

    # ① 服务状态
    print("[1] 服务")
    h = get("/api/health")
    check("服务在线", h.get("ok") is True, str(h))
    # ⛔ uptime 必须很小 → 证明是刚起的进程（不是残留的旧进程）
    check("服务是当前进程（uptime 小）", h.get("uptime", 9999) < 300,
          f"uptime={h.get('uptime')}（可能串台到旧进程）")

    T = f"bill_test_{int(time.time())}"

    # ② 订阅与档位
    print("\n[2] 订阅与档位")
    snap = get(f"/api/billing/subscription?tenant={T}")
    check("新租户默认免费版", snap.get("plan") == "free", str(snap.get("plan")))
    check("显示档位名", snap.get("plan_name") == "免费基础版")
    check("免费版有生成配额", snap.get("quotas", {})
          .get("quota.runs_month", {}).get("limit", 0) > 0)
    plans = get("/api/billing/plans")
    check("档位目录有 4 档", len(plans.get("plans", [])) == 4,
          str(len(plans.get("plans", []))))

    # ③ 付费墙必须拦（HTTP 402）
    print("\n[3] 付费墙（免费版必须被拦）")
    code, r = post("/api/openapi/keys", {"tenant": T, "name": "测试"})
    check("免费版创建 API Key 被拒（402）", code == 402, f"code={code} {r}")
    check("返回升级指引", r.get("upgrade_required") == "feat.open_api", str(r))
    code, r = post("/api/openapi/webhooks",
                   {"tenant": T, "url": "https://example.com/h"})
    check("免费版创建 Webhook 被拒", code == 402, f"code={code}")

    # ④ 升档放行
    print("\n[4] 升档放行")
    code, r = post("/api/billing/plan", {"tenant": T, "plan": "pro"})
    check("切档成功", code == 200 and r.get("ok") is True, str(r)[:120])
    check("快照显示专业版",
          r.get("snapshot", {}).get("plan") == "pro",
          str(r.get("snapshot", {}).get("plan")))
    code, r = post("/api/openapi/keys", {"tenant": T, "name": "收银台"})
    check("专业版可创建 API Key", code == 200 and r.get("ok") is True,
          f"code={code} {str(r)[:120]}")
    check("返回明文一次", isinstance(r.get("key"), str)
          and r["key"].startswith("sgai_"), str(r.get("key"))[:20])
    check("列表只显示掩码",
          all("••••" in x["display"]
              for x in get(f"/api/openapi/keys?tenant={T}")["keys"]))
    code, r = post("/api/openapi/webhooks",
                   {"tenant": T, "url": "https://example.com/h",
                    "events": ["run.done"]})
    check("专业版可创建 Webhook", code == 200 and r.get("ok") is True,
          f"code={code} {str(r)[:100]}")

    # ⑤ 插件与功能包
    print("\n[5] 插件与行业包")
    pl = get("/api/plugins")
    check("插件清单可读", "plugins" in pl)
    check("扫到内置能力包", len(pl.get("plugins", [])) >= 6,
          str(len(pl.get("plugins", []))))
    pk = get("/api/packs")
    check("功能包目录可读", "catalog" in pk and "owned" in pk)

    # ⑥ OpenAPI 规范
    print("\n[6] OpenAPI 规范")
    spec = get("/api/openapi/spec")
    check("是 OpenAPI 3.1", spec.get("openapi") == "3.1.0")
    check("有核心路径", "/api/agents/{id}/run" in spec.get("paths", {}))
    check("声明了鉴权方式",
          "bearerAuth" in spec.get("components", {}).get("securitySchemes", {}))
    check("⛔ 不暴露内部接口（授权卡导入）",
          "/api/billing/license" not in spec.get("paths", {}))

    # ⑦ 配额必须真扣
    print("\n[7] 配额拦截（真实跑一次智能体）")
    src = list(pathlib.Path(
        r"C:\Users\cbw\Desktop\智能工作台\data\groupon\web_images"
    ).glob("*苹果*.jpg"))
    if not src:
        print("  (跳过：没有测试照片)")
        return report()
    b64 = base64.b64encode(src[0].read_bytes()).decode()
    body = {"tenant": T, "inputs": {
        "photos": [f"data:image/jpeg;base64,{b64}"],
        "product": "红富士苹果", "price": "29.9", "unit": "元/箱",
        "brand": "佳佳鲜", "deadline": "今晚 9 点",
        "pickup": "小区自提点", "trust": "山东烟台直发",
        "variant_count": 2}}
    code, r = post("/api/agents/groupon/run", body)
    check("智能体跑通", code == 200 and r.get("status") == "done",
          f"code={code} status={r.get('status')} {r.get('error','')[:80]}")
    snap2 = get(f"/api/billing/subscription?tenant={T}")
    used = snap2.get("quotas", {}).get("quota.runs_month", {}).get("used", 0)
    check("生成次数已扣（=1）", used == 1, f"used={used}")
    # ⛔ 剩余要按**当前档位的上限**算，不能写死数字
    #    （升到 pro 后上限是 10000，剩余 9999）
    q = snap2.get("quotas", {}).get("quota.runs_month", {})
    check("剩余 = 上限 - 已用",
          q.get("remaining") == (q.get("limit") or 0) - used,
          str(q))

    return report()


def report():
    print(f"\n{'='*52}")
    print(f"  通过 {ok} / {ok+fail}")
    for f_ in fails:
        print(f"   ERR {f_}")
    print(f"{'='*52}")
    return 0 if fail == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
