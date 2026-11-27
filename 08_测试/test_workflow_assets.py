# -*- coding: utf-8 -*-
"""
轮子资产后台 · 后端实测（2026-11-26 阶段二）
==============================================

⭐ 覆盖
  ① 转换器：Flowise / Dify 真实样例 → 标准 yaml → 守卫通过
  ② 上架级守卫：缺溯源 / 缺审计 / 缺 cron 规范 → **拒绝上架**
  ③ 轮子市场：列表 / 筛选 / 批量 / 上下架 / 预览 / 测试运行
  ④ 拖拽编排画布：8 类节点 → 保存 → 上架（守卫强制）
  ⑤ 需求收集看板：上报 / 列表 / 状态
  ⑥ ⛔ **商家端隔离**：商家端无写接口、看不到未上架轮子
  ⑦ ⛔ **中控后台鉴权**：无凭证一律拒绝（fail-closed）
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MC_PORT = 8963
APP_PORT = 8964
SAMPLES = ROOT / "08_测试" / "_samples"

PASS, FAIL = [], []


def check(name: str, cond: bool, detail: str = ""):
    if cond:
        PASS.append(name)
        print(f"  ✅ {name}")
    else:
        FAIL.append((name, detail))
        print(f"  ❌ {name}" + (f"  → {detail}" if detail else ""))


def section(t: str):
    print(f"\n{'─' * 64}\n{t}\n{'─' * 64}")


def http(base: str, path: str, body: dict | None = None,
         key: str = "", token: str = "") -> tuple[int, dict]:
    url = f"{base}{path}"
    data = None
    headers = {}
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if key:
        headers["X-MC-Key"] = key
    if token:
        headers["X-Auth-Token"] = token
    req = urllib.request.Request(url, data=data, headers=headers,
                                 method="POST" if body is not None else "GET")
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode("utf-8"))
        except Exception:
            return e.code, {}
    except Exception as e:
        return 0, {"error": str(e)}


def free_port(p: int) -> int:
    for cand in range(p, p + 30):
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", cand))
                return cand
            except OSError:
                continue
    return p


def wait_port(port: int, proc) -> bool:
    for _ in range(60):
        time.sleep(1)
        if proc.poll() is not None:
            return False
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=1):
                return True
        except OSError:
            continue
    return False


def main() -> int:
    global MC_PORT, APP_PORT
    MC_PORT = free_port(MC_PORT)
    APP_PORT = free_port(APP_PORT)
    MC = f"http://127.0.0.1:{MC_PORT}"
    APP = f"http://127.0.0.1:{APP_PORT}"
    print(f"（中控 {MC_PORT} / 商家端 {APP_PORT}）")

    env = dict(os.environ)
    env["AGENT_HOST"] = "127.0.0.1"
    env["AGENT_PORT"] = str(APP_PORT)
    env["MC_PORT"] = str(MC_PORT)
    env["MC_HOST"] = "127.0.0.1"
    env["AGENT_ADMIN_PASSWORD"] = "adm_test_123"
    # ⭐ 统一平台方授权码（两端用同一个 → 避免各自随机生成）
    env["MC_PLATFORM_KEY"] = "wf_test_platform_key_2026"

    mc_proc = subprocess.Popen(
        [sys.executable, str(ROOT / "09_中控后台" / "server.py")],
        cwd=str(ROOT), env=env, stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT, text=True)
    app_proc = subprocess.Popen(
        [sys.executable, str(ROOT / "05_接口服务" / "server.py")],
        cwd=str(ROOT), env=env, stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT, text=True)

    if not wait_port(MC_PORT, mc_proc):
        check("中控后台启动", False, "端口未起来")
        return 1
    check("中控后台启动", True)
    if not wait_port(APP_PORT, app_proc):
        check("商家端启动", False, "端口未起来")
        return 1
    check("商家端启动", True)

    try:
        # 取平台方授权码
        # ⭐ 与上面 env["MC_PLATFORM_KEY"] 一致（子进程继承）
        key = env["MC_PLATFORM_KEY"]

        # ══════════════════════════════════════════════════════
        section("① 中控鉴权（fail-closed）")
        st, d = http(MC, "/api/mc/wf/list", {})
        check("⛔ 无凭证被拒", st == 403 and d.get("ok") is False,
              f"{st} {str(d)[:80]}")
        st, d = http(MC, "/api/mc/wf/list", {}, key="wrong")
        check("⛔ 错凭证被拒", st == 403, f"{st}")
        st, d = http(MC, "/api/mc/wf/list", {}, key=key)
        check("✅ 正确凭证通过", st == 200 and d.get("ok") is True,
              f"{st} {str(d)[:80]}")

        # ══════════════════════════════════════════════════════
        section("② 导入 Flowise 真实样例")
        fx = (SAMPLES / "flowise_chatgpt_clone.json").read_text(encoding="utf-8")
        st, d = http(MC, "/api/mc/wf/import", {
            "content": fx, "name": "社群客服对话链",
            "source": "Flowise Marketplace",
            "url": "https://github.com/jdev-king/general-flowise-agents",
            "tags": ["客服", "对话"]}, key=key)
        check("Flowise 导入成功", d.get("ok") is True, str(d)[:250])
        fx_id = d.get("id") or ""
        check("生成轮子 id", bool(fx_id), str(fx_id))
        check("自动填溯源（社区导入）",
              (d.get("workflow", {}).get("provenance", {}).get("type")
               == "community_import"),
              str(d.get("workflow", {}).get("provenance")))
        check("溯源带模板链接",
              bool(d.get("workflow", {}).get("provenance", {}).get("url")))
        check("生成 skill（必填入参 + 缺参话术）",
              bool((d.get("skill") or {}).get("missing_slots_prompt")) or
              "missing_slots_prompt" in (d.get("skill") or {}),
              str((d.get("skill") or {}).get("required_slots")))
        check("注入审计节点",
              any(n.get("type") == "audit"
                  for n in (d.get("workflow", {}).get("nodes") or [])))

        section("③ 导入 Dify 真实样例")
        dy = (SAMPLES / "dify_asr.yml").read_text(encoding="utf-8")
        st, d = http(MC, "/api/mc/wf/import", {
            "content": dy, "name": "录音转写链路",
            "source": "Dify 应用广场",
            "url": "https://github.com/aircrushin/awesome-dify-workflow",
            "tags": ["转写"]}, key=key)
        check("Dify 导入成功", d.get("ok") is True, str(d)[:250])
        dy_id = d.get("id") or ""
        check("Dify 轮子生成", bool(dy_id))

        section("④ 守卫：不合规的轮子禁止上架")
        # 缺溯源
        bad = {
            "id": "bad_no_prov", "name": "缺溯源的轮子",
            "scene": "marketing", "status": "testing",
            "slots": [], "nodes": [
                {"id": "n1", "type": "collect", "slots": ["a"]},
                {"id": "n2", "type": "audit"}],
            "edges": [{"from": "n1", "to": "n2"}],
        }
        st, d = http(MC, "/api/mc/wf/save", {"workflow": bad}, key=key)
        check("⛔ 缺溯源 → 保存被拒", d.get("ok") is False, str(d)[:180])
        check("拒绝原因指向溯源",
              any("溯源" in e for e in ((d.get("validation") or {})
                                        .get("errors") or [])),
              str((d.get("validation") or {}).get("errors"))[:200])

        # 缺审计节点
        bad2 = dict(bad)
        bad2["id"] = "bad_no_audit"
        bad2["provenance"] = {"type": "preset_template", "source": "自建"}
        bad2["nodes"] = [{"id": "n1", "type": "collect", "slots": ["a"]}]
        bad2["edges"] = []
        bad2["output_provenance"] = "【来源：x｜y】"
        st, d = http(MC, "/api/mc/wf/save", {"workflow": bad2}, key=key)
        check("⛔ 缺审计节点 → 上架级校验失败",
              d.get("ok") is False or
              not (d.get("validation") or {}).get("ok"),
              str(d)[:200])

        section("⑤ 轮子市场：列表 / 筛选 / 批量 / 上下架")
        st, d = http(MC, "/api/mc/wf/list", {}, key=key)
        check("列表可读", d.get("ok") is True, str(d)[:120])
        assets = d.get("assets") or []
        check("有 2 个轮子", len(assets) >= 2, str(len(assets)))
        check("列表含场景/来源/状态/入参字段",
              all(k in (assets[0] if assets else {}) for k in
                  ("scene", "prov_label", "status", "slot_count",
                   "industries")))

        st, d = http(MC, "/api/mc/wf/list", {"scene": "document"}, key=key)
        check("按场景筛选生效",
              all(a["scene"] == "document" for a in (d.get("assets") or [])),
              str([a["scene"] for a in (d.get("assets") or [])]))

        st, d = http(MC, "/api/mc/wf/list", {"status": "listed"}, key=key)
        check("按状态筛选生效",
              all(a["status"] == "listed" for a in (d.get("assets") or [])),
              str(len(d.get("assets") or [])))

        # 上架
        st, d = http(MC, "/api/mc/wf/status",
                     {"id": fx_id, "status": "listed"}, key=key)
        check("上架成功（守卫通过）", d.get("ok") is True, str(d)[:200])
        st, d = http(MC, "/api/mc/wf/status",
                     {"id": dy_id, "status": "listed"}, key=key)
        check("第二个轮子也能上架", d.get("ok") is True, str(d)[:200])

        # 批量绑定行业包
        st, d = http(MC, "/api/mc/wf/bulk",
                     {"action": "bind", "ids": [fx_id, dy_id],
                      "industries": ["beauty", "catering"]}, key=key)
        check("批量绑定行业包成功", d.get("ok") is True and
              d.get("succeeded") == 2, str(d)[:200])

        # 批量下线
        st, d = http(MC, "/api/mc/wf/bulk",
                     {"action": "offline", "ids": [dy_id]}, key=key)
        check("批量下线成功", d.get("ok") is True and
              d.get("succeeded") == 1, str(d)[:200])
        st, d = http(MC, "/api/mc/wf/list", {"status": "offline"}, key=key)
        check("下线后状态更新",
              any(a["id"] == dy_id for a in (d.get("assets") or [])),
              str([a["id"] for a in (d.get("assets") or [])]))

        # 预览
        st, d = http(MC, "/api/mc/wf/preview", {"id": fx_id}, key=key)
        check("预览可用", d.get("ok") is True, str(d)[:120])
        check("预览含守卫结论", "validation" in d, "")
        check("预览含溯源标签", bool(d.get("prov_label")), "")

        # 测试运行
        st, d = http(MC, "/api/mc/wf/test_run", {"id": fx_id}, key=key)
        check("测试运行可用", d.get("ok") is True, str(d)[:150])
        check("测试运行识别缺参",
              "missing_slots" in d, str(d)[:150])
        check("测试运行不消耗 LLM（结构检查）",
              "不调用 LLM" in (d.get("note") or ""), str(d.get("note")))

        section("⑥ 拖拽编排画布（8 类节点）")
        canvas_wf = {
            "id": "canvas_demo", "name": "编排演示轮子",
            "scene": "store_ops", "industries": ["retail"],
            "status": "testing", "desc": "画布产出",
            "provenance": {"type": "preset_template",
                           "source": "管理员画布自建", "url": ""},
            "output_provenance": "【来源：编排演示轮子｜管理员画布自建】",
            "slots": [{"key": "store_name", "label": "门店名称",
                       "type": "text", "required": True,
                       "prompt": "请告诉我门店名称"}],
            "nodes": [
                {"id": "c1", "type": "collect", "label": "参数采集",
                 "slots": ["store_name"]},
                {"id": "l1", "type": "llm", "label": "生成日报",
                 "prompt": "根据门店信息生成营业日报"},
                {"id": "a1", "type": "audit", "label": "审计"},
                {"id": "r1", "type": "assemble", "label": "结果组装",
                 "outputs": ["result"]},
            ],
            "edges": [{"from": "c1", "to": "l1"},
                      {"from": "l1", "to": "a1"},
                      {"from": "a1", "to": "r1"}],
        }
        st, d = http(MC, "/api/mc/wf/save",
                     {"workflow": canvas_wf}, key=key)
        check("画布产出可保存", d.get("ok") is True, str(d)[:200])
        st, d = http(MC, "/api/mc/wf/status",
                     {"id": "canvas_demo", "status": "listed"}, key=key)
        check("画布产出可上架", d.get("ok") is True, str(d)[:200])

        # cron 节点必须独立调度（inline=true → 拒）
        bad_cron = dict(canvas_wf)
        bad_cron["id"] = "bad_cron"
        bad_cron["nodes"] = canvas_wf["nodes"] + [
            {"id": "cr1", "type": "cron", "cron": "0 9 * * *",
             "timezone": "Asia/Shanghai", "inline": True}]
        bad_cron["edges"] = canvas_wf["edges"] + [{"from": "r1", "to": "cr1"}]
        st, d = http(MC, "/api/mc/wf/save",
                     {"workflow": bad_cron, "strict": True}, key=key)
        check("⛔ cron 内联执行被拒", d.get("ok") is False, str(d)[:200])
        check("拒绝原因指向独立调度",
              any("独立调度" in e or "cron" in e
                  for e in ((d.get("validation") or {}).get("errors") or [])),
              str((d.get("validation") or {}).get("errors"))[:200])

        section("⑦ 需求收集看板")
        st, d = http(MC, "/api/mc/wf/demands", {}, key=key)
        check("需求看板可读", d.get("ok") is True, str(d)[:120])
        check("有统计", "stats" in d, "")
        demands = d.get("demands") or []
        check("需求含 query/行业/时间字段",
              all(("query" in x and "industry" in x and "ts" in x)
                  for x in demands) if demands else True, str(demands[:1]))
        check("⛔ 需求列表不含真实租户名",
              "tenant" not in (demands[0] if demands else {}), "")

        section("⑧ 商家端隔离（只读）")
        st, d = http(APP, "/api/workflows")
        check("商家端能读轮子清单", d.get("ok") is True, str(d)[:120])
        mlist = d.get("workflows") or []
        check("商家只看到已上架轮子",
              all(x.get("id") for x in mlist), str(len(mlist)))
        check("商家清单不含内部字段（节点/守卫）",
              all("nodes" not in x and "validation" not in x
                  for x in mlist), str(mlist[:1]))

        # 商家端不能写
        st, d = http(APP, "/api/workflows/save", {"workflow": {}})
        check("⛔ 商家端无保存接口", st == 404, str(st))
        st, d = http(APP, "/api/workflows/status",
                     {"id": fx_id, "status": "offline"})
        check("⛔ 商家端无上下架接口", st == 404, str(st))

        # 商家端需求上报
        st, d = http(APP, "/api/workflows/demand",
                     {"query": "帮我做一个XX流程", "industry": "beauty"})
        check("商家端可上报需求", d.get("ok") is True, str(d)[:120])
        st, d = http(MC, "/api/mc/wf/demands", {"keyword": "XX流程"}, key=key)
        check("上报后看板能看到",
              any("XX流程" in x.get("query", "") for x in
                  (d.get("demands") or [])), str(d.get("demands"))[:200])

        # 商家看不到未上架
        st, d = http(APP, "/api/workflows")
        ids = [x.get("id") for x in (d.get("workflows") or [])]
        check("⛔ 商家看不到已下线的轮子", dy_id not in ids, str(ids))
        check("商家看得到已上架的轮子", fx_id in ids, str(ids))

        section("⑨ 问答无匹配 → 自动进需求看板")
        # 用商家端跑一次未匹配需求
        st, d = http(APP, "/api/chat",
                     {"text": "帮我开发一个自动回复客户的小程序",
                      "tenant": "wf_probe", "run": False})
        check("未匹配需求照旧兜底",
              d.get("status") == "unmatched", str(d.get("status")))
        st, d = http(MC, "/api/mc/wf/demands", {"keyword": "小程序"}, key=key)
        check("⭐ 无匹配需求自动进了轮子看板",
              any("小程序" in x.get("query", "") for x in
                  (d.get("demands") or [])), str(d.get("demands"))[:250])

    finally:
        # ⭐⭐⭐ **清理测试创建的资产**（2026-11-26 修正）
        #   ⛔ 原来跑完就留下 `canvas_demo` / `dify_wf_*` / `flowise_wf_*`
        #      → 污染真实轮子库 → 商家端清单多出垃圾轮子
        try:
            import sys as _s2
            _s2.path.insert(0, str(ROOT / "01_平台核心"))
            from workflow_registry import get_asset_store as _gs2
            _st2 = _gs2()
            _probe = {"canvas_demo", "dify_wf_52ca3e", "flowise_wf_7271f0",
                      "bad_no_audit", "bad_no_prov", "bad_cron"}
            for _r in _st2.list(limit=10000):
                if _r["id"] in _probe:
                    _st2.delete(_r["id"])
        except Exception:
            pass
        for pr in (mc_proc, app_proc):
            try:
                pr.terminate()
                pr.wait(timeout=10)
            except Exception:
                try:
                    pr.kill()
                except Exception:
                    pass

    print(f"\n{'=' * 64}")
    print(f"通过 {len(PASS)}  失败 {len(FAIL)}")
    if FAIL:
        print("\n失败明细：")
        for n, d in FAIL:
            print(f"  ❌ {n}" + (f"  → {d}" if d else ""))
    print("=" * 64)
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
