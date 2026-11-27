# -*- coding: utf-8 -*-
"""
分支判断节点 · 真实条件求值 单元测试（2026-11-26 任务3）
===========================================================

⭐ **必须全覆盖的 8 个场景（任务书 §6）**
  ① 普通条件命中分支
  ② 条件不命中、触发跳过
  ③ 多分支互斥择优
  ④ 变量为空兜底默认分支
  ⑤ 表达式语法错误兜底
  ⑥ 嵌套多层分支链路
  ⑦ 无任何分支命中兜底
  ⑧ 存量旧轮子回归兼容

⭐ 另外覆盖：
  · 变量来源仅两类（① 规则）
  · 强制日志六要素（④ 规则）
  · 边界兜底三类（③ 规则）
  · 性能：未命中分支 0 LLM（⑤ 规则）
  · 幂等：同样输入 → 同样决策（红线 §4.4）
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "01_平台核心"))

from workflow_guard import validate_workflow                    # noqa: E402
from wheel_branch import (BranchDecision, evaluate_branch_node,  # noqa: E402
                          evaluate_expression, extract_variables,
                          has_template_ref, node_has_dynamic_condition,
                          check_branch_expressions, check_branch_idempotent,
                          check_branch_variables)
from wheel_runner import WheelRunner, _branch_dynamic          # noqa: E402
from workflow_registry import get_asset_store                  # noqa: E402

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


# ═════════════════════════════════════════════════════════════════════
#  测试夹具
# ═════════════════════════════════════════════════════════════════════
def make_branch_node(branches, nid="B1", label="分支"):
    return {"id": nid, "type": "branch", "label": label, "branches": branches}


def make_edges(handles_to_targets):
    return [{"from": "B1", "to": t, "source_handle": h}
            for h, t in handles_to_targets]


def run_chain(inputs, node, edges, outputs=None):
    """模拟一次分支求值。"""
    return evaluate_branch_node(node, edges, inputs, outputs or {})


# ═════════════════════════════════════════════════════════════════════
def main() -> int:
    # ──────────────────────────────────────────────
    section("① 场景1：普通条件命中分支")
    # ──────────────────────────────────────────────
    node = make_branch_node([
        {"id": "t", "name": "是VIP", "condition": "{{is_vip}} == true"},
        {"id": "f", "name": "非VIP", "condition": "{{is_vip}} == false"},
        {"id": "d", "name": "默认", "condition": "", "is_default": True}])
    edges = make_edges([("true", "L1"), ("false", "L2")])
    d = run_chain({"is_vip": "是"}, node, edges)
    check("命中 VIP 分支", d.selected_name == "是VIP", d.selected_name)
    check("未命中分支被跳过", d.skipped_nodes == ["L2"], str(d.skipped_nodes))
    check("命中分支下游保留", "L1" not in d.skipped_nodes)

    # ──────────────────────────────────────────────
    section("② 场景2：条件不命中、触发跳过")
    # ──────────────────────────────────────────────
    d2 = run_chain({"is_vip": "否"}, node, edges)
    check("命中非VIP分支", d2.selected_name == "非VIP", d2.selected_name)
    check("VIP 分支被跳过", d2.skipped_nodes == ["L1"], str(d2.skipped_nodes))
    check("跳过的是真节点 id", all(isinstance(s, str) and s for s in d2.skipped_nodes))

    # ──────────────────────────────────────────────
    section("③ 场景3：多分支互斥择优")
    # ──────────────────────────────────────────────
    node3 = make_branch_node([
        {"id": "a", "name": "高分", "condition": "{{score}} >= 90"},
        {"id": "b", "name": "中分", "condition": "{{score}} >= 60"},
        {"id": "c", "name": "低分", "condition": "{{score}} >= 0"},
        {"id": "d", "name": "默认", "condition": "", "is_default": True}])
    edges3 = make_edges([("a", "A"), ("b", "B"), ("c", "C")])
    for score, want, skips in ((95, "高分", ["B", "C"]),
                               (70, "中分", ["A", "C"]),
                               (10, "低分", ["A", "B"]),
                               (-1, "默认", ["A", "B", "C"])):
        d3 = run_chain({"score": score}, node3, edges3)
        check(f"互斥：score={score} → {want}", d3.selected_name == want,
              d3.selected_name)
        check(f"互斥：score={score} 跳过其余", set(d3.skipped_nodes) == set(skips),
              str(d3.skipped_nodes))
        # ⭐ 互斥：多个条件同时为 True 时，**只选第一条**
        #   （results 是各分支条件各自的结果；互斥体现在 selected）
        _trues = [i for i, r in enumerate(d3.results) if r]
        if _trues:
            _first = node3["branches"][_trues[0]]["name"]
            check(f"互斥：score={score} 选第一条命中分支",
                  d3.selected_name == _first,
                  f"选中={d3.selected_name} 第一条={_first}")

    # ──────────────────────────────────────────────
    section("④ 场景4：变量为空兜底默认分支")
    # ──────────────────────────────────────────────
    d4 = run_chain({"is_vip": ""}, node, edges)
    check("空值 → 走默认分支", d4.selected_name == "默认", d4.selected_name)
    check("空值 → 记录原因", d4.reason in ("var_missing", "no_match"), d4.reason)
    check("空值 → 不崩链", d4.error_code in ("", "E086"), d4.error_code)

    # 变量完全不存在
    d4b = run_chain({}, node, edges)
    check("变量不存在 → 走默认分支", d4b.selected_name == "默认", d4b.selected_name)
    check("变量不存在 → 标注缺失", bool(d4b.missing_vars) or
          d4b.reason in ("var_missing", "no_match"),
          f"missing={d4b.missing_vars} reason={d4b.reason}")

    # ──────────────────────────────────────────────
    section("⑤ 场景5：表达式语法错误兜底")
    # ──────────────────────────────────────────────
    for bad in ("{{x}} == ", ")))", "@@@ ###", "{{x} > 1", "=="):
        got, reason, detail = evaluate_expression(bad, {"x": 1}, {})
        check(f"语法错误不崩：{bad!r}", got is False, str(got))
        check(f"语法错误有原因：{bad!r}",
              reason in ("parse_error", "var_missing", "syntax_error"), reason)
    # 走默认分支而不是中断
    node5 = make_branch_node([
        {"id": "a", "name": "坏的", "condition": ")))"},
        {"id": "d", "name": "默认", "condition": "", "is_default": True}])
    d5 = run_chain({"x": 1}, node5, make_edges([("a", "A")]))
    check("语法错误 → 走默认分支", d5.selected_name == "默认", d5.selected_name)
    check("语法错误 → 不中断（返回决策）", isinstance(d5, BranchDecision))

    # ──────────────────────────────────────────────
    section("⑥ 场景6：嵌套多层分支链路")
    # ──────────────────────────────────────────────
    # B1 → (t) B2 → (t2) DEEP / (f2) MID
    node_b1 = make_branch_node([
        {"id": "t", "name": "一级命中", "condition": "{{lvl1}} == 1"},
        {"id": "d", "name": "一级默认", "condition": "", "is_default": True}],
        nid="B1")
    node_b2 = make_branch_node([
        {"id": "t2", "name": "二级命中", "condition": "{{lvl2}} == 2"},
        {"id": "f2", "name": "二级默认", "condition": "", "is_default": True}],
        nid="B2")
    edges_nested = [
        {"from": "B1", "to": "B2", "source_handle": "t"},
        {"from": "B1", "to": "B1DEF", "source_handle": "d"},
        {"from": "B2", "to": "DEEP", "source_handle": "t2"},
        {"from": "B2", "to": "MID", "source_handle": "f2"},
    ]
    d6 = evaluate_branch_node(node_b1, edges_nested, {"lvl1": 1}, {})
    check("嵌套：一级命中", d6.selected_name == "一级命中", d6.selected_name)
    check("嵌套：一级跳过默认支路", "B1DEF" in d6.skipped_nodes,
          str(d6.skipped_nodes))
    check("嵌套：二级分支未受影响", "B2" not in d6.skipped_nodes,
          str(d6.skipped_nodes))
    # 二级单独求值
    d6b = evaluate_branch_node(node_b2, edges_nested, {"lvl2": 2}, {})
    check("嵌套：二级命中", d6b.selected_name == "二级命中", d6b.selected_name)
    check("嵌套：二级跳过 sibling", d6b.skipped_nodes == ["MID"],
          str(d6b.skipped_nodes))
    # 多层互不串流
    check("嵌套：二级跳过不含一级节点",
          "B1DEF" not in d6b.skipped_nodes, str(d6b.skipped_nodes))

    # ──────────────────────────────────────────────
    section("⑦ 场景7：无任何分支命中兜底")
    # ──────────────────────────────────────────────
    node7 = make_branch_node([
        {"id": "a", "name": "A", "condition": "{{x}} == 999"}])
    d7 = run_chain({"x": 1}, node7, make_edges([("a", "A")]))
    check("无默认分支 → 不崩", d7.reason == "no_match", d7.reason)
    check("无默认分支 → 记录错误码", d7.error_code == "E087", d7.error_code)
    check("无默认分支 → 返回决策对象", isinstance(d7, BranchDecision))

    # 有默认但都不命中 → 走默认
    node7b = make_branch_node([
        {"id": "a", "name": "A", "condition": "{{x}} == 999"},
        {"id": "d", "name": "默认", "condition": "", "is_default": True}])
    d7b = run_chain({"x": 1}, node7b, make_edges([("a", "A")]))
    check("都不命中 → 走默认", d7b.selected_name == "默认", d7b.selected_name)
    check("都不命中 → 原因 no_match", d7b.reason == "no_match", d7b.reason)

    # ──────────────────────────────────────────────
    section("⑧ 场景8：存量旧轮子回归兼容")
    # ──────────────────────────────────────────────
    store = get_asset_store()
    _legacy = 0
    _legacy_dynamic = 0
    for r0 in store.list(limit=10000):
        # ⛔ 排除测试专用轮子（它们本来就是要动态路由的）
        if r0["id"].startswith("branch_") or r0["id"].endswith("_probe"):
            continue
        wf = store.load(r0["id"])
        for b in (wf.get("nodes") or []):
            if str(b.get("type") or "") != "branch":
                continue
            _legacy += 1
            if _branch_dynamic(b):
                _legacy_dynamic += 1
    check("存量轮子存在分支节点", _legacy >= 10, str(_legacy))
    # ⭐ **2026-11-26 任务1 更新**：5 套预制轮子已改造成真实条件分支
    #   → 它们**应当**参与动态路由（这正是任务1 的目标）
    #   ⛔ 但**社区轮子**（25 个）一个都不许参与
    _ALLOWED = {"cs_bad_review_reply", "mkt_campaign_sequence",
                "mkt_group_welcome", "cs_visit_sop",
                "retail_season_clearance"}
    _comm_dyn = 0
    _preset_dyn = set()
    for _r0 in store.list(limit=10000):
        _wf0 = store.load(_r0["id"])
        _hit0 = False
        for _n0 in (_wf0.get("nodes") or []):
            if str(_n0.get("type") or "") == "branch" and _branch_dynamic(_n0):
                _hit0 = True
        if not _hit0:
            continue
        if _r0.get("prov_type") == "community_import":
            _comm_dyn += 1
        else:
            _preset_dyn.add(_r0["id"])
    check("⛔ 社区轮子无分支参与动态路由", _comm_dyn == 0, str(_comm_dyn))
    check("⛔ 参与动态路由的预制轮子恰为任务1 的 5 套",
          _preset_dyn == _ALLOWED, str(sorted(_preset_dyn)))

    # 存量轮子执行 → 不跳过任何节点
    runner = WheelRunner(tenant="demo")
    # ① 语义占位条件的轮子 → 走旧路径，不跳过任何节点
    _wf = store.load("cs_store_faq")
    _inputs = {s["key"]: "测试" for s in (_wf.get("slots") or [])}
    _res = runner.run("cs_store_faq", _inputs)
    _skipped = [lg["id"] for lg in _res.node_log if lg["status"] == "skipped"]
    check("⛔ 语义占位条件轮子无节点被跳过", not _skipped, str(_skipped))
    check("⛔ 语义占位条件轮子无分支决策", not _res.branch_decisions,
          str(len(_res.branch_decisions)))

    # ② ⭐ 改造后的预制轮子 → 按条件真分岔
    _cases = [
        ("cs_bad_review_reply",
         {"review_content": "等太久", "rating": "1", "issue_type": "等位"},
         "重度", ["l2", "l3"]),
        ("cs_bad_review_reply",
         {"review_content": "还不错", "rating": "5", "issue_type": "服务"},
         "轻度", ["l3", "l4"]),
        ("mkt_campaign_sequence",
         {"activity": "双十一", "product": "口红", "deadline": "11.11",
          "stage": "预热"},
         "预热", ["l2", "l3"]),
        ("mkt_group_welcome",
         {"customer_type": "新客", "customer_name": "小王",
          "store_name": "XX店"},
         "新客", ["l_old", "l_vip"]),
    ]
    for _aid, _inp, _want, _want_skip in _cases:
        _res = runner.run(_aid, _inp)
        _bd = _res.branch_decisions[0] if _res.branch_decisions else {}
        check(f"⭐ {_aid} 命中「{_want}」", _bd.get("selected_name") == _want,
              str(_bd.get("selected_name")))
        _sk = [lg["id"] for lg in _res.node_log if lg["status"] == "skipped"]
        for _w in _want_skip:
            check(f"⭐ {_aid} 跳过 {_w}", _w in _sk, str(_sk))

    # ──────────────────────────────────────────────
    section("⑨ 变量来源仅两类（① 规则）")
    # ──────────────────────────────────────────────
    d9 = run_chain({"slot_a": "值A"},
                   make_branch_node([
                       {"id": "a", "name": "入参分支",
                        "condition": "{{slot_a}} == 值A"},
                       {"id": "d", "name": "默认", "condition": "",
                        "is_default": True}]),
                   make_edges([("a", "A")]))
    check("顶层用户入参可判断", d9.selected_name == "入参分支", d9.selected_name)

    d9b = run_chain({}, make_branch_node([
        {"id": "a", "name": "上游分支",
         "condition": "{{up1.score}} > 50"},
        {"id": "d", "name": "默认", "condition": "", "is_default": True}]),
        make_edges([("a", "A")]),
        outputs={"up1": {"score": 88}})
    check("上游节点输出可判断", d9b.selected_name == "上游分支", d9b.selected_name)

    # ⛔ 不允许读取「全局运行时变量」
    _vars = extract_variables("{{slot_a}} > 1")
    check("变量抽取只取表达式内的", _vars == [("slot_a", "")], str(_vars))

    # ──────────────────────────────────────────────
    section("⑩ 强制日志六要素（④ 规则）")
    # ──────────────────────────────────────────────
    d10 = run_chain({"is_vip": "是"}, node, edges)
    dd = d10.to_dict()
    check("日志①原始表达式文本",
          bool(dd["expressions"]) and
          dd["expressions"][0].get("condition") == "{{is_vip}} == true")
    check("日志②变量实时快照", "is_vip" in dd["snapshots"], str(dd["snapshots"]))
    check("日志③布尔判断结果", isinstance(dd["results"], list) and
          len(dd["results"]) == len(dd["expressions"]))
    check("日志④命中分支ID/名称",
          bool(dd["selected_id"]) and bool(dd["selected_name"]))
    check("日志⑤跳过节点清单", isinstance(dd["skipped_nodes"], list))
    check("日志⑥失败原因", bool(dd["reason"]))
    check("日志可读摘要", "分支求值" in d10.log_line())

    # ──────────────────────────────────────────────
    section("⑪ 边界兜底三类（③ 规则）")
    # ──────────────────────────────────────────────
    check("兜底①解析失败→默认",
          run_chain({"is_vip": "是"}, make_branch_node([
              {"id": "a", "name": "坏表达式", "condition": "###"},
              {"id": "d", "name": "默认", "condition": "",
               "is_default": True}]), make_edges([("a", "A")])).selected_name
          == "默认")
    check("兜底②变量缺失→默认",
          run_chain({}, node, edges).selected_name == "默认")
    check("兜底③语法非法→不中断",
          evaluate_expression(")))", {}, {})[0] is False)

    # ──────────────────────────────────────────────
    section("⑫ 性能：未命中分支 0 LLM / 0 API（⑤ 规则）")
    # ──────────────────────────────────────────────
    wf_probe = {
        "id": "branch_zero_token_probe", "name": "零token测试",
        "version": "1.0.0", "scene": "marketing", "industries": ["all"],
        "status": "listed", "desc": "", "tags": [],
        "slots": [{"key": "mode", "label": "模式", "type": "text",
                   "required": True, "prompt": "请提供模式"}],
        "nodes": [
            {"id": "C1", "type": "collect", "label": "采集", "slots": ["mode"]},
            {"id": "B1", "type": "branch", "label": "模式分支",
             "branches": [
                 {"id": "t", "name": "A路", "condition": "{{mode}} == A"},
                 {"id": "f", "name": "B路", "condition": "{{mode}} == B"},
                 {"id": "d", "name": "默认", "condition": "",
                  "is_default": True}]},
            {"id": "L1", "type": "llm", "label": "A路LLM",
             "prompt": "写一段文案A"},
            {"id": "L2", "type": "llm", "label": "B路LLM",
             "prompt": "写一段文案B"},
            {"id": "AUD", "type": "audit", "label": "审计"},
            {"id": "AS", "type": "assemble", "label": "组装",
             "outputs": ["result"]}],
        "edges": [
            {"from": "C1", "to": "B1", "source_handle": "source"},
            {"from": "B1", "to": "L1", "source_handle": "true"},
            {"from": "B1", "to": "L2", "source_handle": "false"},
            {"from": "L1", "to": "AUD", "source_handle": "source"},
            {"from": "L2", "to": "AUD", "source_handle": "source"},
            {"from": "AUD", "to": "AS", "source_handle": "source"}],
        "provenance": {"type": "preset_template", "source": "零token测试",
                       "url": "", "url_kind": "source"},
        "output_provenance": "【来源：零token测试】",
    }
    _wf_chk = dict(wf_probe)
    _wf_chk["status"] = "draft"          # ⛔ 上架级校验要求 draft
    _v = validate_workflow(_wf_chk, for_listing=True)
    check("零token测试轮子过守卫", _v["ok"], str(_v["errors"][:1]))
    store.save(wf_probe)
    try:
        rr = WheelRunner(tenant="demo")
        _res_a = rr.run("branch_zero_token_probe", {"mode": "A"})
        _llm_a = [lg for lg in _res_a.node_log
                  if lg["type"] == "llm" and lg["status"] == "ok"]
        check("命中 A → 只执行 1 个 LLM", len(_llm_a) == 1, str(len(_llm_a)))
        _res_b = rr.run("branch_zero_token_probe", {"mode": "B"})
        _llm_b = [lg for lg in _res_b.node_log
                  if lg["type"] == "llm" and lg["status"] == "ok"]
        check("命中 B → 只执行 1 个 LLM", len(_llm_b) == 1, str(len(_llm_b)))
        check("⭐ 未命中分支的 LLM 完全没跑",
              len(_llm_a) + len(_llm_b) == 2,
              f"{len(_llm_a)}+{len(_llm_b)}")
        _skipped_b = [lg["id"] for lg in _res_b.node_log
                      if lg["status"] == "skipped"]
        check("未命中分支节点标记为 skipped", "L1" in _skipped_b, str(_skipped_b))
    finally:
        try:
            store.delete("branch_zero_token_probe")
        except Exception:
            pass

    # ──────────────────────────────────────────────
    section("⑬ 幂等：同样输入 → 同样决策（红线 §4.4）")
    # ──────────────────────────────────────────────
    _d1 = run_chain({"is_vip": "是"}, node, edges)
    _d2 = run_chain({"is_vip": "是"}, node, edges)
    check("幂等：命中分支一致", _d1.selected_name == _d2.selected_name)
    check("幂等：跳过清单一致", _d1.skipped_nodes == _d2.skipped_nodes)
    check("幂等：结果一致", _d1.results == _d2.results)
    check("幂等：快照一致", _d1.snapshots == _d2.snapshots)

    # ──────────────────────────────────────────────
    section("⑭ 守卫用校验函数")
    # ──────────────────────────────────────────────
    _issues = check_branch_expressions(node)
    check("表达式合法性：合法分支无 error 级问题",
          not [i for i in _issues if i.get("code") == "E027"], str(_issues))
    _bad_issues = check_branch_expressions(
        make_branch_node([{"id": "x", "name": "坏", "condition": "((a"}]))
    check("表达式合法性：括号不配平报 E085",
          any(i["code"] == "E085" for i in _bad_issues), str(_bad_issues))
    _idem = check_branch_idempotent(make_branch_node([
        {"id": "dup", "name": "A", "condition": "{{x}} == 1"},
        {"id": "dup", "name": "B", "condition": "{{x}} == 2"}]))
    check("幂等守卫：重复分支 ID 报 E085",
          any(i["code"] == "E085" for i in _idem), str(_idem))
    _var_issues = check_branch_variables(
        make_branch_node([{"id": "a", "name": "A",
                           "condition": "{{undefined_var}} == 1"}]),
        [], known_slots=["known_var"])
    check("变量完整性：未知变量报 E086",
          any(i["code"] == "E086" for i in _var_issues), str(_var_issues))
    # ⛔ 字面量（右值裸词）**不能**被当成「未定义变量」
    _lit_issues = check_branch_variables(
        make_branch_node([{"id": "a", "name": "A",
                           "condition": "{{known_var}} == VIP"}]),
        [], known_slots=["known_var"])
    check("变量完整性：右值字面量不误报", not _lit_issues, str(_lit_issues))

    # ──────────────────────────────────────────────
    section("⑮ 兼容判据函数")
    # ──────────────────────────────────────────────
    check("模板引用检测：{{x}} → True", has_template_ref("{{x}} == 1"))
    check("模板引用检测：{{#n.v#}} → True", has_template_ref("{{#n.v#}} > 1"))
    check("模板引用检测：语义占位 → False",
          not has_template_ref("rating >= 4"))
    check("动态判据：含引用 → True",
          node_has_dynamic_condition(node))
    check("动态判据：语义占位 → False",
          not node_has_dynamic_condition(make_branch_node([
              {"id": "a", "name": "A", "condition": "rating >= 4"}])))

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
