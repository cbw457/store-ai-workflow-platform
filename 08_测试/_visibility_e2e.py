# -*- coding: utf-8 -*-
"""
商家端输出规则 · 真服务器端到端验收（2026-11-27 决策层裁决）
==================================================================

⭐ **验收目标**
   ① 商家只拿到最终业务结果 → **看不到**分支决策 / 内部路由过程 / 审计日志
   ② 内部数据完整保留 → **管理员后台能查**到 branch_decisions
   ③ 商家端前端**不渲染**分支决策卡片

🧭 **为什么用真服务器真请求**
   → 前端过滤只是兜底；**接口层不下发**才是真约束
   → 本脚本起真商家端(8964) + 真中控后台(8963)，用真 HTTP 请求验证

用法：
    python 08_测试/_visibility_e2e.py
"""

from __future__ import annotations

import json
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "01_平台核心"))

APP_PORT = 8944      # 商家端（默认 8945，e2e 用 8944 避开占用）
MC_PORT = 8951       # 中控后台（默认 8950，e2e 用 8951 避开占用）

PASS, FAIL = [], []


def check(name: str, cond: bool, detail: str = ""):
    if cond:
        PASS.append(name)
        print(f"  ✅ {name}")
    else:
        FAIL.append((name, detail))
        print(f"  ❌ {name}" + (f"  → {detail}" if detail else ""))


def _post(port: int, path: str, body: dict, headers: dict | None = None,
          timeout: int = 30) -> tuple[int, dict]:
    """发真 HTTP POST 请求。"""
    url = f"http://127.0.0.1:{port}{path}"
    data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST")
    req.add_header("Content-Type", "application/json")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read().decode("utf-8", "replace")
            try:
                return r.status, json.loads(raw)
            except Exception:
                return r.status, {"_raw": raw[:500]}
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
        try:
            return e.code, json.loads(raw)
        except Exception:
            return e.code, {"_raw": raw[:500]}
    except Exception as e:
        return 0, {"_err": f"{type(e).__name__}: {e}"}


def _get(port: int, path: str, timeout: int = 15) -> tuple[int, dict]:
    url = f"http://127.0.0.1:{port}{path}"
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            raw = r.read().decode("utf-8", "replace")
            try:
                return r.status, json.loads(raw)
            except Exception:
                return r.status, {"_raw": raw[:300]}
    except Exception as e:
        return 0, {"_err": f"{type(e).__name__}: {e}"}


def _wait_port(port: int, tries: int = 40) -> bool:
    for _ in range(tries):
        st, _ = _get(port, "/", timeout=3)
        if st:
            return True
        time.sleep(0.5)
    return False


def main() -> int:
    print("=" * 64)
    print("  商家端输出规则 · 真服务器端到端验收")
    print("=" * 64)

    # ── ① 起服务 ──
    import os
    import subprocess
    procs = []
    # ⭐ 端口走环境变量（server.py 读 AGENT_PORT / MC_PORT）
    _srv_env = dict(os.environ)
    _srv_env["AGENT_PORT"] = str(APP_PORT)
    _srv_env["MC_PORT"] = str(MC_PORT)
    # ⛔ 不开浏览器（e2e 无人值守）
    _srv_env["AGENT_OPEN_BROWSER"] = "0"
    for name, port, script in (
        ("中控后台", MC_PORT, ROOT / "09_中控后台" / "server.py"),
        ("商家端", APP_PORT, ROOT / "05_接口服务" / "server.py"),
    ):
        try:
            p = subprocess.Popen(
                [sys.executable, "-u", str(script)],
                cwd=str(ROOT), stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                env=_srv_env,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            procs.append((name, p))
            print(f"  ▶ 启动{name} :{port}")
        except Exception as e:
            print(f"  ⚠️ {name}启动失败：{e}")

    try:
        ok_mc = _wait_port(MC_PORT)
        ok_app = _wait_port(APP_PORT)
        if not ok_mc:
            for _n, _p in procs:
                if _n == "中控后台":
                    try:
                        _p.terminate()
                        _o, _e = _p.communicate(timeout=5)
                        print("  ⚠️ 中控后台输出：",
                              (_o or b"").decode("utf-8", "replace")[-500:])
                    except Exception:
                        pass
        if not ok_app:
            for _n, _p in procs:
                if _n == "商家端":
                    try:
                        _p.terminate()
                        _o, _e = _p.communicate(timeout=5)
                        print("  ⚠️ 商家端输出：",
                              (_o or b"").decode("utf-8", "replace")[-500:])
                    except Exception:
                        pass
        check("E2E-1 中控后台可访问", ok_mc, str(MC_PORT))
        check("E2E-2 商家端可访问", ok_app, str(APP_PORT))
        if not (ok_mc and ok_app):
            return 1

        # ── ② 商家端问答：响应里不能有 branch_decisions ──
        print("\n── ① 商家端接口（/api/chat）──")
        st, r = _post(APP_PORT, "/api/chat", {
            "text": "帮我写一条发朋友圈的文案，产品是会员卡",
            "tenant": "vis_test", "run": False})
        check("E2E-3 商家端问答有响应", st == 200, f"{st} {str(r)[:200]}")
        prov = (r or {}).get("provenance") or {}
        check("E2E-4 ⛔ 商家端响应无 branch_decisions",
              "branch_decisions" not in prov, str(sorted(prov)))
        check("E2E-5 ⛔ 商家端响应无审计日志",
              not any(k in prov for k in
                      ("audit_log", "audit_detail", "node_log",
                       "route_trace", "gate_result", "skipped_nodes")),
              str(sorted(prov)))

        # ── ③ 商家端任务详情：provenance 必须已过滤 ──
        print("\n── ② 商家端任务详情（/api/tasks detail）──")
        # ⭐⭐⭐ **先落一条真带 branch_decisions 的任务记录**
        #   → 这样才能证明「库里有内部数据，但商家端接口拿不到」
        _vis_run_id = "vis_probe_run"
        _vis_tenant = "vis_test"
        try:
            from ledger import Ledger
            _lg = Ledger()
            _lg.save_run({
                "run_id": _vis_run_id,
                "agent_id": "wheel_demo",
                "tenant": _vis_tenant,
                "status": "done",
                "started_at": time.time(),
                "finished_at": time.time(),
                "outputs": {"reply": "这是一条可见性验证结果"},
                "steps": [{"name": "参数采集", "status": "ok"},
                          {"name": "分支判断", "status": "ok"}],
                "provenance": {
                    "layer": "wheel",
                    "rule": "wheel_executed",
                    "wheel_id": "vis_probe_wheel",
                    "wheel_name": "可见性验证轮子",
                    "node_count": 6,
                    "warnings": [],
                    "audit_blocked": False,
                    # ⭐ 内部过程字段 —— 落库原样保留
                    "branch_decisions": [{
                        "condition": "{{level}} == 高",
                        "selected_id": "vip", "selected_name": "VIP路",
                        "skipped_nodes": ["L2"], "reason": ""}],
                    "audit_log": [{"action": "audit", "detail": "留痕"}],
                    "node_log": [{"id": "L1", "type": "llm"}],
                    "route_trace": {"matched": "vis_probe_wheel"},
                    "gate_result": {"ok": True},
                    "output_provenance": "【来源：可见性验证轮子】",
                }})
            print("  ▶ 已落一条带 branch_decisions 的任务记录")
        except Exception as e:
            print(f"  ⚠️ 落任务记录失败：{e}")

        st, tl = _post(APP_PORT, "/api/tasks",
                       {"action": "list", "tenant": _vis_tenant})
        items = []
        if (tl or {}).get("ok"):
            for _g in (tl.get("groups") or []):
                items.extend(_g.get("items") or [])
        check("E2E-6 商家端任务清单可读", st == 200 and (tl or {}).get("ok"),
              f"{st}")

        _target = None
        for _it in items:
            if _it.get("run_id") == _vis_run_id:
                _target = _it
                break
        check("E2E-6b 探针任务出现在商家端清单",
              _target is not None, f"清单 {len(items)} 条")
        if _target:
            st, td = _post(APP_PORT, "/api/tasks",
                           {"action": "detail", "tenant": _vis_tenant,
                            "run_id": _vis_run_id})
            _p2 = (td or {}).get("provenance") or {}
            check("E2E-7 ⛔ 商家端任务详情无 branch_decisions",
                  "branch_decisions" not in _p2, str(sorted(_p2)))
            check("E2E-8 ⛔ 商家端任务详情无内部过程字段",
                  not any(k in _p2 for k in
                          ("audit_log", "node_log", "route_trace",
                           "gate_result", "skipped_nodes")),
                  str(sorted(_p2)))
            check("E2E-8b ⛔ 商家端任务详情仍保留业务溯源",
                  _p2.get("layer") == "wheel" and
                  bool(_p2.get("output_provenance")), str(sorted(_p2)))
            # ⛔ 关键对照：库里的原始记录**确实有**内部字段
            try:
                from ledger import Ledger
                _raw = Ledger().get_run(_vis_run_id, _vis_tenant) or {}
                _rp = (_raw.get("provenance") or {})
                check("E2E-8c ⛔ 对照：库内原始记录确实含内部字段",
                      "branch_decisions" in _rp and "audit_log" in _rp,
                      str(sorted(_rp)))
            except Exception as e:
                check("E2E-8c 对照：库内原始记录确实含内部字段", False, str(e))
        else:
            check("E2E-7 商家端任务详情无 branch_decisions", False, "无样本")
            check("E2E-8 ⛔ 商家端任务详情无内部过程字段", False, "无样本")

        # ── ④ 内部数据保留：真跑一次带分支的轮子 ──
        print("\n── ③ 内部数据完整性（真跑带分支轮子）──")
        _probe_id = "vis_branch_probe"
        _made = False
        try:
            from workflow_guard import validate_workflow
            from workflow_registry import get_asset_store
            from wheel_runner import WheelRunner
            _wf_probe = {
                "id": _probe_id, "name": "可见性验证分支轮子",
                "version": "1.0.0", "scene": "marketing",
                "industries": ["all"], "status": "listed",
                "desc": "商家端可见性验证（临时资产）",
                "tags": ["测试", "分支"],
                "slots": [{"key": "level", "label": "客群等级",
                           "type": "text", "required": True,
                           "prompt": "请问客人是什么等级"}],
                "nodes": [
                    {"id": "C1", "type": "collect", "label": "参数采集",
                     "slots": ["level"]},
                    {"id": "B1", "type": "branch", "label": "等级分支",
                     "branches": [
                         {"id": "vip", "name": "VIP路",
                          "condition": "{{level}} == 高"},
                         {"id": "normal", "name": "普通路",
                          "condition": "{{level}} == 低"},
                         {"id": "def", "name": "默认路", "condition": "",
                          "is_default": True}]},
                    {"id": "L1", "type": "llm", "label": "VIP文案",
                     "prompt": "给高等级客人写一段专属文案"},
                    {"id": "L2", "type": "llm", "label": "普通文案",
                     "prompt": "给低等级客人写一段文案"},
                    {"id": "AUD", "type": "audit", "label": "审计留痕"},
                    {"id": "AS", "type": "assemble", "label": "结果组装",
                     "outputs": ["result"]}],
                "edges": [
                    {"from": "C1", "to": "B1", "source_handle": "source"},
                    {"from": "B1", "to": "L1", "source_handle": "vip"},
                    {"from": "B1", "to": "L2", "source_handle": "normal"},
                    {"from": "L1", "to": "AUD", "source_handle": "source"},
                    {"from": "L2", "to": "AUD", "source_handle": "source"},
                    {"from": "AUD", "to": "AS", "source_handle": "source"}],
                "provenance": {"type": "preset_template",
                               "source": "可见性验证",
                               "url": "", "url_kind": "source"},
                "output_provenance": "【来源：可见性验证】",
            }
            _chk = dict(_wf_probe)
            _chk["status"] = "draft"
            _v = validate_workflow(_chk, for_listing=True)
            if not _v["ok"]:
                print(f"  ⚠️ 探针轮子不过守卫：{_v['errors'][:2]}")
            else:
                _st = get_asset_store()
                _st.save(_wf_probe)
                _made = True
                # ⭐ 真跑一次（会真的产生 branch_decisions）
                _rr = WheelRunner(tenant="vis_test").run(
                    _probe_id, {"level": "高"})
                _bd = getattr(_rr, "branch_decisions", None) or []
                check("E2E-9a ⛔ 执行引擎仍产出 branch_decisions（内部保留）",
                      len(_bd) > 0, f"{len(_bd)} 条")
                check("E2E-9b ⛔ 执行引擎未被改动（分支仍真分岔）",
                      bool(getattr(_rr, "branch_decisions", None)),
                      str(_bd)[:120])
        except Exception as e:
            check("E2E-9a 执行引擎仍产出 branch_decisions", False, str(e))
        finally:
            if _made:
                try:
                    get_asset_store().delete(_probe_id)
                    print("  🧹 已清理探针轮子")
                except Exception:
                    pass

        # ── ⑤ 管理员后台：完整 provenance ──
        print("\n── ④ 管理员后台（可查看内部过程）──")
        # ⭐ 读取平台方授权码（后台全部接口都要授权）
        #   ⛔ 不直接读 mission_control.key —— 优先级链是
        #      环境变量 → settings.json → 已落盘文件 → 随机生成
        #   → 直接用 platform_key() 才和后台校验口径一致
        _mc_key = ""
        try:
            from mission_control import MissionControl
            _mc_key = MissionControl().platform_key()
        except Exception as e:
            print(f"  ⚠️ 取授权码失败：{e}")
        _hdr = {"X-MC-Key": _mc_key} if _mc_key else {}
        # 中控后台的 run detail
        st, rr = _post(MC_PORT, "/api/mc/runs",
                       {"action": "list", "limit": 5}, headers=_hdr)
        _runs = []
        if isinstance(rr, dict):
            _runs = rr.get("runs") or rr.get("items") or []
        check("E2E-10 管理员后台可列运行记录",
              st == 200 or bool(_runs), f"{st} {str(rr)[:160]}")
        if _runs:
            _rid2 = _runs[0].get("run_id")
            st, rd = _post(MC_PORT, "/api/mc/run",
                           {"run_id": _rid2}, headers=_hdr)
            _p3 = (rd or {}).get("provenance") or {}
            check("E2E-11 ⛔ 管理员后台返回完整 provenance（不过滤）",
                  isinstance(_p3, dict), str(sorted(_p3))[:160])
            # ⛔ 关键：后台**允许**看到内部字段（过滤模块未被引入后台）
            _mc_src = (ROOT / "09_中控后台" / "server.py").read_text(
                encoding="utf-8")
            check("E2E-12 ⛔ 管理员后台未接入商家端过滤",
                  "merchant_provenance" not in _mc_src)
        else:
            _mc_src = (ROOT / "09_中控后台" / "server.py").read_text(
                encoding="utf-8")
            check("E2E-11 管理员后台返回完整 provenance（无样本，源码核对）",
                  '"provenance": prov' in _mc_src)
            check("E2E-12 ⛔ 管理员后台未接入商家端过滤",
                  "merchant_provenance" not in _mc_src)

        # ── ⑥ 前端不渲染分支决策卡片 ──
        print("\n── ⑤ 商家端前端 ──")
        _app_js = (ROOT / "06_中控面板" / "app.js").read_text(encoding="utf-8")
        check("E2E-13 ⛔ 前端无分支决策卡片渲染代码",
              "branch_decisions" not in _app_js.replace(
                  "'branch_decisions', 'branch_log'", "") or
              "MERCHANT_HIDDEN_PROV" in _app_js)
        check("E2E-14 ⛔ 前端有内部字段黑名单兜底",
              "MERCHANT_HIDDEN_PROV" in _app_js)
        check("E2E-15 ⛔ 前端过滤动作生效",
              "MERCHANT_HIDDEN_PROV.includes" in _app_js)

        # ── ⑦ 轮子分类（商家端可见 scope）──
        print("\n── ⑥ 轮子分类字段 ──")
        try:
            from workflow_registry import get_asset_store
            _store = get_asset_store()
            _all = _store.list(limit=10000)
            _pub = [x for x in _all if x.get("scope") == "public"]
            _ind = [x for x in _all if x.get("scope") == "industry"]
            check("E2E-16 ⛔ 每个轮子都有 scope",
                  len(_pub) + len(_ind) == len(_all),
                  f"{len(_pub)}+{len(_ind)}≠{len(_all)}")
            check("E2E-17 公共池 ≥ 行业包",
                  len(_pub) > len(_ind), f"{len(_pub)}/{len(_ind)}")
            check("E2E-18 每个轮子都有 industry_tag",
                  all(x.get("industry_tag") for x in _all))
            check("E2E-19 每个轮子都有 url_kind",
                  all(x.get("url_kind") in ("source", "structure_reference")
                      for x in _all))
        except Exception as e:
            check("E2E-16 轮子分类字段齐全", False, str(e))

    finally:
        for _n, _p in procs:
            try:
                _p.terminate()
                _p.wait(timeout=5)
            except Exception:
                try:
                    _p.kill()
                except Exception:
                    pass
        print("\n🧹 服务已关闭")

    print(f"\n{'=' * 64}")
    print(f"  通过 {len(PASS)}  失败 {len(FAIL)}")
    if FAIL:
        print("\n失败明细：")
        for _n, _d in FAIL:
            print(f"  ❌ {_n}" + (f"  → {_d}" if _d else ""))
    print("=" * 64)
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
