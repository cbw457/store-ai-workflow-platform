# -*- coding: utf-8 -*-
"""
42 套商家工作流轮子 · 批量入库（2026-11-26 阶段三）
=====================================================

⭐ **本脚本是阶段三的交付执行器**
  ① 42 套业务规格（`wheel_specs.py`）→ 标准 workflow.yaml + skill.yaml → 守卫 → 上架
  ② 25 个**真实社区模板**（Flowise / Dify 真实导出文件）→ 转换器 → 守卫 → 上架
  ③ 每批入库后**自动跑回归 + 守卫**

⛔⛔⛔ **溯源诚实性铁律**
──────────────────────────────────────────────────────────────
  · 42 套业务规格 → `preset_template`（模板预制兜底）
      理由：**社区没有"朋友圈定时朋友圈""差评回复"这类业务场景模板**
      → 用社区模板的**结构骨架 + 提示词范式**自建
      → `source` 里写清参考了哪个社区仓库（可追溯）
  · 25 个社区模板 → `community_import`（开源社区导入）
      → **真实文件 + 真实 URL**（下载时记录）
  ⛔ 绝不把预制模板标成社区导入（造假溯源 = 最严重的违规）
  ⛔ 绝不把社区导入标成预制（低估社区贡献，浪费替换机会）

⭐ **行业包挂载规则**（任务书统一规则⑤）
  · 美业包 → 美业 5 套
  · 餐饮包 → 餐饮 5 套
  · 零售包 → 零售 4 套
  · 通用轮子（industry=all）→ **全行业挂载**
"""

from __future__ import annotations

import json
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "01_平台核心"))

from workflow_converter import convert_any, parse_source      # noqa: E402
from workflow_guard import (validate_workflow, build_skill_yaml,   # noqa: E402
                            dump_yaml, WorkflowValidationError)
from workflow_registry import get_asset_store, STATUS_LISTED   # noqa: E402
from wheel_specs import WHEELS, summary                        # noqa: E402
from wheel_specs import build_scope_fields                    # noqa: E402

SAMPLES = ROOT / "08_测试" / "_samples" / "community"

# ⭐ 社区模板 → 真实仓库路径（下载时记录，保证溯源 URL 可验证）
COMMUNITY_META = {
    "flowise_ChatGPT_Clone.json": (
        "jdev-king/general-flowise-agents",
        "ChatGPT Clone/ChatGPT Clone Chatflow.json"),
    "flowise_Content_Creation.json": (
        "jdev-king/general-flowise-agents",
        "Content Creation Team/Content Creation Team Agents.json"),
    "flowise_Customer_Support.json": (
        "jdev-king/general-flowise-agents",
        "Customer Support/Customer Support Agent Chatflow.json"),
    "flowise_Invoice_Analyzer.json": (
        "jdev-king/general-flowise-agents",
        "Invoice Analyzer/Invoice Analyzer Chatflow.json"),
    "flowise_Research_Agent.json": (
        "jdev-king/general-flowise-agents",
        "Research Agent/Research Agent Chatflow.json"),
    "flowise_SoftDev_Team.json": (
        "jdev-king/general-flowise-agents",
        "Software Development Team/Software Development Team Agents.json"),
}
#: Dify 模板统一来自这个仓库
DIFY_REPO = "aircrushin/awesome-dify-workflow"

#: ⭐ n8n 模板来自这个仓库
N8N_REPO = "zengfr/n8n-workflow-all-templates"
#: ⭐ Langflow 模板来自这个仓库
LANGFLOW_REPO = "Empreiteiro/langflow-templates"

#: ⭐ 新格式样例目录（2026-11-26 任务2）
EXT_SAMPLES = ROOT / "08_测试" / "_samples" / "community_ext"


def _dify_path(fname: str) -> str:
    """从本地文件名反推 Dify 仓库里的原始路径。"""
    stem = fname[len("dify_"):]
    return f"DSLs/{stem}"


def _community_provenance(fname: str) -> tuple[str, str, str]:
    """→ (type, source, url)"""
    if fname.startswith("flowise_"):
        repo, path = COMMUNITY_META[fname]
        return ("community_import", repo,
                f"https://github.com/{repo}/blob/main/{path.replace(' ', '%20')}")
    if fname.startswith("n8n_"):
        # ⭐ n8n：仓库 + 原文件名（仓库内路径很深，用文件名 + 仓库链接）
        return ("community_import", N8N_REPO,
                f"https://github.com/{N8N_REPO}/search?q={fname[4:]}&type=code")
    if fname.startswith("lf_"):
        # ⭐ Langflow
        return ("community_import", LANGFLOW_REPO,
                f"https://github.com/{LANGFLOW_REPO}/search?q={fname[3:]}&type=code")
    return ("community_import", DIFY_REPO,
            f"https://github.com/{DIFY_REPO}/blob/main/{_dify_path(fname).replace(' ', '%20')}")


# ═════════════════════════════════════════════════════════════════════
#  ① 42 套业务规格入库
# ═════════════════════════════════════════════════════════════════════
def build_from_specs() -> list[dict]:
    """把 `wheel_specs.WHEELS` 转成标准 workflow dict。"""
    out = []
    for w in WHEELS:
        wf = {
            "id": w["id"],
            "name": w["name"],
            "version": w["version"],
            "scene": w["scene"],
            "industries": list(w["industries"]),
            "status": "draft",
            "desc": w["desc"],
            "tags": list(w["tags"]),
            "slots": [dict(s) for s in w["slots"]],
            "nodes": [dict(n) for n in w["nodes"]],
            "edges": [dict(e) for e in w["edges"]],
            "provenance": dict(w["provenance"]),
            "output_provenance": (
                f"【来源：{w['name']}｜{w['provenance']['source']}】"),
        }
        wf["provenance"]["imported_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
        # ⭐⭐⭐ **入库强制分类标签**（2026-11-27 决策层裁决）
        #   scope / industry_tag / note —— 公共池 / 行业包
        #   → 显式值优先，缺省按 industries 自动推导（存量轮子免手改）
        _sf = build_scope_fields(
            wf.get("industries") or [],
            w.get("scope"), w.get("industry_tag"), w.get("note"))
        wf["provenance"]["scope"] = _sf["scope"]
        wf["provenance"]["industry_tag"] = _sf["industry_tag"]
        wf["provenance"]["scope_note"] = _sf["scope_note"]
        wf["scope"] = _sf["scope"]
        wf["industry_tag"] = _sf["industry_tag"]
        # ⛔ 顶层不放 note —— 规范位置是 provenance.scope_note
        #   （顶层再放一份 → YAML 出现两个同名 note，冗余且易被误读）
        wf.pop("note", None)
        # ⛔ 守卫要求：cron 节点必须 inline=False
        for n in wf["nodes"]:
            if n.get("type") == "cron":
                n["inline"] = False
                n.setdefault("timezone", "Asia/Shanghai")
        out.append(wf)
    return out


# ═════════════════════════════════════════════════════════════════════
#  ② 25 个社区模板入库
# ═════════════════════════════════════════════════════════════════════
def build_from_community(include_ext: bool = True) -> list[dict]:
    """真实社区模板 → 转换器 → 标准 workflow。"""
    out = []
    _dirs = [SAMPLES]
    if include_ext and EXT_SAMPLES.is_dir():
        _dirs.append(EXT_SAMPLES)
    _files: list[Path] = []
    for _d in _dirs:
        for f in sorted(_d.iterdir()):
            if f.suffix not in (".yml", ".yaml", ".json"):
                continue
            if f.name.startswith(("api_", "batch_", "rt_", "b0", "b4", "b8")):
                continue
            _files.append(f)
    for f in _files:
        try:
            raw, _ = parse_source(f.read_text(encoding="utf-8"))
        except Exception as e:
            print(f"  ⚠️ {f.name} 解析失败：{e}")
            continue
        ptype, source, url = _community_provenance(f.name)
        res = convert_any(
            raw,
            name=f.stem,
            source=source,
            url=url,
            tags=["社区导入"])
        if not res.ok:
            print(f"  ⚠️ {f.name} 转换失败：{'; '.join(res.errors)[:80]}")
            continue
        wf = res.workflow
        # ⛔ 溯源必须是 community_import + 真实 URL
        wf["provenance"] = {
            "type": ptype,
            "type_name": "开源社区导入",
            "source": source,
            "url": url,
            "imported_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "community_ref": f.name,
            "url_kind": "source",
        }
        # ⭐⭐⭐ **入库强制分类标签**（2026-11-27 决策层裁决）
        #   社区轮子默认走**二次标签评审**的结论：
        #     ① industries 只有 all（不绑定行业）→ 公共池 public
        #     ② industries 含具体行业 → 行业包 industry
        #   → 预检通过后才做归属评审；模糊的先落公共池 + 待观察
        _sf = build_scope_fields(
            wf.get("industries") or [],
            wf.get("scope"), wf.get("industry_tag"), wf.get("note"))
        wf["provenance"]["scope"] = _sf["scope"]
        wf["provenance"]["industry_tag"] = _sf["industry_tag"]
        wf["provenance"]["scope_note"] = _sf["scope_note"]
        wf["scope"] = _sf["scope"]
        wf["industry_tag"] = _sf["industry_tag"]
        # ⛔ 顶层不放 note —— 规范位置是 provenance.scope_note
        wf.pop("note", None)
        wf["output_provenance"] = f"【来源：{wf.get('name', '')}｜{source}】"
        wf["status"] = "draft"
        wf["desc"] = f"社区导入：{wf.get('name', f.stem)}"
        wf["tags"] = list(wf.get("tags") or []) + ["社区导入"]
        out.append(wf)
    return out


# ═════════════════════════════════════════════════════════════════════
#  ③ 入库执行
# ═════════════════════════════════════════════════════════════════════
def ingest(wfs: list[dict], store, *, strict: bool = True,
           label: str = "") -> dict:
    """批量入库（含守卫校验 + 上架）。"""
    ok_list, fail_list, warn_list = [], [], []
    for wf in wfs:
        try:
            v = validate_workflow(wf, for_listing=strict)
            if not v["ok"]:
                fail_list.append((wf["id"], "; ".join(v["errors"])[:120]))
                continue
            saved = store.save(wf, validate_strict=strict)
            st = store.set_status(wf["id"], STATUS_LISTED)
            if not st.get("ok"):
                fail_list.append((wf["id"],
                                  f"上架被拒：{st.get('error')}"))
                continue
            ok_list.append(wf["id"])
            if saved.get("validation", {}).get("warnings"):
                warn_list.append((wf["id"],
                                  saved["validation"]["warnings"]))
        except WorkflowValidationError as e:
            fail_list.append((wf["id"], "; ".join(e.errors)[:120]))
        except Exception as e:
            fail_list.append((wf["id"], f"{type(e).__name__}: {e}"))
    return {"ok": ok_list, "fail": fail_list, "warn": warn_list,
            "label": label}


def main() -> int:
    # ⭐ 支持只重建某一类（社区轮子重转 → 用于重新本地化）
    only = ""
    if "--only-community" in sys.argv:
        only = "community"
    elif "--only-specs" in sys.argv:
        only = "specs"
    store = get_asset_store()
    print("=" * 66)
    print("阶段三 · 42 套商家工作流轮子批量入库")
    print("=" * 66)

    specs = build_from_specs()
    s = summary()
    print(f"\n【规格库】{s['total']} 套  场景={s['by_scene']}")
    print(f"         行业={s['by_industry']}  溯源={s['by_provenance']}")

    # ── 批次 1：42 套业务规格 ──
    print("\n── 批次 1/2：42 套业务规格（模板预制兜底）──")
    r1 = ingest(specs, store, strict=True, label="业务规格") if only != "community" \
        else {"ok": [], "fail": [], "warn": [], "label": "跳过"}
    print(f"  入库 {len(r1['ok'])}/{len(specs)}")
    for i, e in r1["fail"]:
        print(f"  ❌ {i}: {e}")

    # ── 批次 2：25 个社区模板 ──
    print("\n── 批次 2/2：社区模板（开源社区导入）──")
    comm = build_from_community()
    print(f"  待入库社区模板 {len(comm)} 个")
    # ⛔ 重转前先删旧资产（否则 id 变化会留下孤儿）
    # ⭐⭐⭐ **2026-11-27 加固：只删「本脚本管得到的」社区轮子**
    #   ⚠️ 实测事故：`ingest_wheels.py` 批量重导时，
    #      把**阶段三新抓的 45 条 n8n 轮子**一起冲掉了
    #      → 它们 id 是长英文名，不在本脚本的社区模板集合里
    #   → 修法：只删 **id 出现在本次 comm 集合里** 的旧资产
    #      （重转语义不变，但不会误伤外部导入的轮子）
    _managed_ids = {w["id"] for w in comm}
    if only == "community":
        for _r in store.list(limit=100000):
            if _r.get("prov_type") != "community_import":
                continue
            if _r["id"] not in _managed_ids:
                continue          # ⛔ 不属于本脚本 → 不碰
            store.delete(_r["id"])
    r2 = ingest(comm, store, strict=True, label="社区模板")
    print(f"  入库 {len(r2['ok'])}/{len(comm)}")
    for i, e in r2["fail"]:
        print(f"  ❌ {i}: {e}")

    # ── 汇总 ──
    all_rows = store.list(limit=10000)
    by_prov = {}
    by_scene = {}
    by_ind = {}
    for r in all_rows:
        p = r.get("prov_type") or "?"
        by_prov[p] = by_prov.get(p, 0) + 1
        sc = r.get("scene") or "?"
        by_scene[sc] = by_scene.get(sc, 0) + 1
        for i in (r.get("industries") or []):
            by_ind[i] = by_ind.get(i, 0) + 1

    print("\n" + "=" * 66)
    print(f"库内轮子总数：{len(all_rows)}")
    print(f"  按溯源：{by_prov}")
    print(f"  按场景：{by_scene}")
    print(f"  按行业：{by_ind}")
    listed = [r for r in all_rows if r.get("status") == STATUS_LISTED]
    print(f"  已上架：{len(listed)}")
    print("=" * 66)

    if r1["fail"] or r2["fail"]:
        print("\n⚠️ 有失败项（见上），请检查")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
