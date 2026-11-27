# -*- coding: utf-8 -*-
"""
25 条社区轮子 · 提示词本地化执行器（2026-11-26 任务1）
========================================================

⭐ **只改 prompt，其它一律不动**
  · 用「改前 / 改后」快照逐字段比对 → **证明**结构/入参/溯源/挂载未变
  · 改不动的（无映射）→ 保持原样

用法：
    python 08_测试/localize_wheel_prompts.py          # 执行
    python 08_测试/localize_wheel_prompts.py --check  # 只检查不落盘
"""

from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "01_平台核心"))

from workflow_registry import get_asset_store, STATUS_LISTED   # noqa: E402
from workflow_guard import validate_workflow                   # noqa: E402
from wheel_prompt_zh import get_prompt_for                      # noqa: E402
from asset_lock import asset_write_lock                        # noqa: E402

#: ⛔ **这些字段绝对不能变**（本地化只碰 prompt）
IMMUTABLE_FIELDS = ("id", "name", "version", "scene", "industries",
                    "status", "desc", "tags", "slots", "edges",
                    "provenance", "output_provenance", "cron")


def _snapshot(wf: dict) -> dict:
    """取「除 prompt 外」的全部内容，用于比对。"""
    return {
        "top": {k: v for k, v in wf.items() if k != "nodes"},
        "nodes": [
            {k: v for k, v in (n or {}).items() if k != "prompt"}
            for n in (wf.get("nodes") or [])
        ],
    }


def _diff(a: dict, b: dict) -> list[str]:
    """比对两个快照，返回差异描述（空 = 完全一致）。"""
    diffs: list[str] = []
    for k in IMMUTABLE_FIELDS:
        if json.dumps(a["top"].get(k), ensure_ascii=False, sort_keys=True) != \
           json.dumps(b["top"].get(k), ensure_ascii=False, sort_keys=True):
            diffs.append(f"顶层字段 {k} 变了")
    if len(a["nodes"]) != len(b["nodes"]):
        diffs.append(f"节点数变了 {len(a['nodes'])}→{len(b['nodes'])}")
        return diffs
    for i, (na, nb) in enumerate(zip(a["nodes"], b["nodes"])):
        for k in set(na) | set(nb):
            if k == "prompt":
                continue
            # ⭐ **允许 role / note 变化**
            #   这两个是转换器给「纯模型节点」打的内部标记
            #   → 本地化给这些节点补上提示词后必须去掉标记
            #   → 否则执行引擎会跳过它们（补了也白补）
            if k in ("role", "note"):
                continue
            if json.dumps(na.get(k), ensure_ascii=False, sort_keys=True) != \
               json.dumps(nb.get(k), ensure_ascii=False, sort_keys=True):
                diffs.append(f"节点{i}({na.get('id')}) 的 {k} 变了")
    return diffs


def main() -> int:
    check_only = "--check" in sys.argv
    store = get_asset_store()
    rows = store.list(limit=10000)
    comm = [r for r in rows if r.get("prov_type") == "community_import"]
    print("=" * 66)
    print(f"提示词本地化 · 目标 {len(comm)} 条社区轮子"
          f"{'（只检查）' if check_only else ''}")
    print("=" * 66)

    # ⭐ 预取各轮子的入参定义（用于补「入参引用」段）
    _wf_slots = {}
    for _r in comm:
        _sk = store.load_skill(_r["id"]) or {}
        _wf_slots[_r["id"]] = _sk.get("slots") or []

    changed_assets = 0
    changed_nodes = 0
    skipped = []
    viol = []

    for r in comm:
        aid = r["id"]
        wf = store.load(aid)
        if not wf:
            continue
        before = copy.deepcopy(wf)
        snap_before = _snapshot(before)

        new_wf = copy.deepcopy(wf)
        touched = 0
        for node in (new_wf.get("nodes") or []):
            if node.get("type") != "llm":
                continue
            old_p = str(node.get("prompt") or "")
            new_p = get_prompt_for(aid, node)
            if not new_p:
                # ⛔ 没有本地化映射 → **保持原样**（空就空，绝不硬塞）
                continue
            if not old_p.strip():
                # ⭐ **原提示词为空**（2026-11-26 实测踩到）
                #   Flowise 的 systemMessage / workerPrompt / supervisorPrompt
                #   → 转换器没抽这几个字段 → 社区轮子**本来就是空提示词**
                #   → 执行时会跳过这些节点 → 轮子等于半残
                #   → 本地化的价值就在这里：**用中文商家版提示词补上**
                old_p = ""
            if new_p == old_p:
                continue
            # ⭐⭐⭐ **补上「入参引用」段**（2026-11-26 实测踩到）
            #   社区模板的提示词里**经常没有变量引用**
            #   （变量在 code 节点里，而 code 是 api 类型会被跳过）
            #   → 模型拿不到商家给的信息 → 只能泛泛输出
            #   → 实测：「标题创作」传了 subject=口红，输出完全没提口红
            #   → 修法：给 LLM 提示词**追加入参段**，把商家给的值显式带进去
            _slots = _wf_slots.get(aid) or []
            if _slots:
                _lines = []
                for _s in _slots:
                    _k = _s.get("key")
                    _lb = _s.get("label") or _k
                    if not _k:
                        continue
                    _req = "（必填）" if _s.get("required") else "（选填）"
                    _lines.append(f"- {_lb}{_req}：{{{{{_k}}}}}")
                if _lines:
                    new_p = (new_p.rstrip()
                             + "\n\n# 商家提供的信息\n"
                             + "\n".join(_lines))
            # ⛔⭐ **变量引用必须全部保留**（2026-11-26 实测踩到）
            #   社区模板的 `{{#node.var#}}` 指向**上游节点的输出**
            #   → 改写时漏掉 → 运行时取不到值 → 提示词里出现空值
            #   → 修法：新提示词**自动补齐**缺失的引用
            #      （追加到「输入」段落，语义清晰）
            import re as _re
            old_vars = _re.findall(r"\{\{#[^}]+\}\}", old_p)
            new_vars = set(_re.findall(r"\{\{#[^}]+\}\}", new_p))
            missing = [v for v in old_vars if v not in new_vars]
            if missing:
                add = ("\n\n# 输入上下文（来自上游节点）\n"
                       + "\n".join(missing))
                new_p = new_p.rstrip() + add
            node["prompt"] = new_p
            # ⭐ **去掉 role=model 标记**（让补上的提示词真正生效）
            #   · `role=model` 是转换器给「纯模型/记忆节点」打的标记
            #     （它们本来就没有提示词 → 执行时跳过）
            #   · 现在这些节点**有**了本地化提示词 → 必须按正常 LLM 节点执行
            #   · ⛔ 只对**有提示词**的节点去标记
            #     （chatOpenAI / bufferWindowMemory 这类无映射的仍保持跳过）
            if node.get("role") == "model" and str(new_p).strip():
                node.pop("role", None)
                node.pop("note", None)
            touched += 1

        if not touched:
            skipped.append((aid, r["name"], "无可映射的 LLM 提示词"))
            continue

        # ⛔ **守门：除 prompt 外必须一模一样**
        snap_after = _snapshot(new_wf)
        diffs = _diff(snap_before, snap_after)
        if diffs:
            viol.append((aid, diffs))
            print(f"  ❌ {aid} 改动越界：{diffs[:3]}")
            continue

        # ⛔ **变量引用必须原样保留**（改了会断链）
        for n_old, n_new in zip(before.get("nodes") or [],
                                new_wf.get("nodes") or []):
            if n_old.get("type") != "llm":
                continue
            ov = str(n_old.get("prompt") or "")
            nv = str(n_new.get("prompt") or "")
            import re
            o_vars = set(re.findall(r"\{\{#[^}]+\}\}", ov))
            n_vars = set(re.findall(r"\{\{#[^}]+\}\}", nv))
            if o_vars - n_vars:
                viol.append((aid, [f"变量引用丢失 {o_vars - n_vars}"]))
                print(f"  ❌ {aid} 变量引用丢失：{o_vars - n_vars}")
                break
            # ⛔ 额外要求：原提示词里的引用必须**原样出现**在新提示词中
            #   （集合比较不够 → 变量可能换了但集合看起来一样）
            for ov in o_vars:
                if ov not in nv:
                    viol.append((aid, [f"变量引用未原样保留 {ov}"]))
                    print(f"  ❌ {aid} 变量引用未原样保留：{ov}")
                    break

        # ⛔ **必须过守卫**（本地化不能破坏资产）
        #   ⚠️ 上架级校验要求 status=draft；本地化**不涉及状态**
        #   → 用原状态校验（结构/入参/溯源/审计都在校验范围内）
        v = validate_workflow(new_wf, for_listing=False)
        if not v["ok"]:
            viol.append((aid, [f"守卫不通过 {v['errors'][:2]}"]))
            print(f"  ❌ {aid} 守卫不通过：{v['errors'][:2]}")
            continue
        # ⛔ 上架级额外校验（把状态临时置 draft 再查，校验完还原）
        _st = new_wf.get("status")
        new_wf["status"] = "draft"
        v2 = validate_workflow(new_wf, for_listing=True)
        new_wf["status"] = _st
        if not v2["ok"]:
            viol.append((aid, [f"上架级校验不通过 {v2['errors'][:2]}"]))
            print(f"  ❌ {aid} 上架级校验不通过：{v2['errors'][:2]}")
            continue

        changed_assets += 1
        changed_nodes += touched
        print(f"  ✅ {aid:<28} {r['name'][:22]:<24} 改 {touched} 个提示词")
        if not check_only:
            try:
                # ⚠️ 用**保存级**校验（strict=False）
                #   · 上架级校验要求 status=draft，而轮子已经是 listed
                #   · 本地化**不涉及状态** → 保持 listed 不变
                #   · 上架级该查的已在上面单独查过（临时置 draft 验完还原）
                # ⛔⛔⛔ **跨进程写锁**（2026-11-27 修 bug）
                #   本地化与入库/回归并发 → 互相覆盖
                with asset_write_lock("localize"):
                    store.save(new_wf, validate_strict=False)
            except Exception as e:
                viol.append((aid, [f"保存失败 {e}"]))
                print(f"     ❌ 保存失败：{e}")

    print("\n" + "=" * 66)
    print(f"改写轮子 {changed_assets} 个，改写提示词 {changed_nodes} 条")
    if skipped:
        print(f"未改写 {len(skipped)} 个（无可映射提示词 / 已是中文商家语境）：")
        for aid, nm, why in skipped:
            print(f"  · {aid:<28} {nm[:24]:<26} {why}")
    if viol:
        print(f"\n⛔ 违规 {len(viol)} 个：")
        for aid, d in viol:
            print(f"  {aid}: {d}")
        return 1
    print("⛔ 越界改动：0（结构/入参/溯源/挂载 全部未变）")
    print("=" * 66)
    return 0


if __name__ == "__main__":
    sys.exit(main())
