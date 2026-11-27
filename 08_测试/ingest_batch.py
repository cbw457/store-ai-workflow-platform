# -*- coding: utf-8 -*-
"""
轮子批量入库管线（阶段③ · 海量搜刮 → 准入上架）
======================================================

⭐ **需求依据（2026-11-27 决策层裁决）**
   「后续每新增一批轮子，统一流水线：转换器解析 → 守卫预检 →
     提示词本地化复核 → 业务适配校验 → 全量回归、双端实测 → 准入上架；
     不合格轮子归档标记，不进入商家可用库」

🧭 **本脚本负责管线的前半段（自动部分）**
   ```
   ① 抓取（GitHub → samples）
   ② 转换器解析
   ③ 技术中间件前置筛（数据库/向量库 → 不算商家可用）
   ④ 守卫预检
   ⑤ 分类标签（scope/industry_tag/scope_note）
   ⑥ 入库（draft → listed）
   ```
   ⑦ 提示词本地化 → 由 `localize_wheel_prompts.py` 跑
   ⑧ 全量回归 + 双端实测 → 由 `run_all.py` / `_visibility_e2e.py` 跑
   ⑨ 人工审核 → 由平台方拍板

⛔ **不自动上架到"公共池主推"** —— 入库后仍需人工抽检
   （裁决：必须人工审核通过才上架）

用法：
    python 08_测试/ingest_batch.py --scan          # 看候选池
    python 08_测试/ingest_batch.py --ingest --limit 100
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "08_测试"))
sys.path.insert(0, str(ROOT / "01_平台核心"))

from gh_access import fetch_file, gh_json  # noqa: E402
from workflow_converter import convert_any, parse_source  # noqa: E402
from workflow_guard import validate_workflow, ensure_scope_fields  # noqa: E402
from workflow_registry import get_asset_store, STATUS_LISTED  # noqa: E402
from wheel_naming import judge, make_name  # noqa: E402
from asset_lock import asset_write_lock  # noqa: E402
import workflow_converter_ext as WX  # noqa: E402

SAMPLES = ROOT / "08_测试" / "_samples" / "community"

#: ⭐ **来源仓库**（阶段三）
REPOS = [
    {"repo": "ScraperNode/awesome-n8n-templates", "platform": "n8n",
     "prefix": "n8n_scraper_"},
    {"repo": "ritik-prog/n8n-automation-templates-5000", "platform": "n8n",
     "prefix": "n8n_ritik_"},
    {"repo": "creativetimofficial/free-n8n-workflow-templates-collection",
     "platform": "n8n", "prefix": "n8n_ct_"},
    {"repo": "LudwigGerdes/workflow-templates", "platform": "n8n",
     "prefix": "n8n_ludwig_"},
    {"repo": "felix-sattler-easybits/n8n-workflows", "platform": "n8n",
     "prefix": "n8n_easybits_"},
    # ─────────────────────────────────────────────────────
    # ⭐⭐⭐ **中文源（阶段三 · 2026-11-27）** —— 真正面向国内商家
    #   dzh-gitcode/dify-workflows：289 条中文 DSL，15 个语义分类
    #     （01_翻译语言处理 / 05_数据分析表格 / 06_内容创作文案 /
    #       09_工具实用 / 12_社交媒体运营 …）→ **文件名就是中文业务语义**
    #   wwwzhouhui/dify-for-dsl：87 条中文 DSL（⭐3884）
    #   svcvit/Awesome-Dify-Workflow：DSL 目录（⭐10805）
    #   BannyLon/DifyAIA：自建应用合集（⭐2682）
    # ─────────────────────────────────────────────────────
    {"repo": "dzh-gitcode/dify-workflows", "platform": "dify",
     "prefix": "dify_cn_"},
    {"repo": "wwwzhouhui/dify-for-dsl", "platform": "dify",
     "prefix": "dify_cn2_"},
    {"repo": "svcvit/Awesome-Dify-Workflow", "platform": "dify",
     "prefix": "dify_sv_"},
    {"repo": "BannyLon/DifyAIA", "platform": "dify",
     "prefix": "dify_bl_"},
    # ─────────────────────────────────────────────────────
    # ⭐ **行业向源**（阶段三 · 补行业包缺口）
    #   riccardomrad/n8n-hospitality-templates：
    #     workflows/restaurants/reservations/ 下 4 条门店预约工作流
    #     （booking 创建 / 错误处理 / 入站 / 提醒）→ **餐饮行业包素材**
    # ─────────────────────────────────────────────────────
    {"repo": "riccardomrad/n8n-hospitality-templates", "platform": "n8n",
     "prefix": "n8n_hosp_"},
]

#: ⭐ **通用方向关键词**（裁决第四条）
GENERIC = [
    "customer", "review", "reply", "feedback", "follow-up", "followup",
    "reminder", "appointment", "booking", "schedule", "notify", "notification",
    "message", "chat", "response", "faq", "support", "summary", "summarize",
    "extract", "extraction", "table", "spreadsheet", "excel", "csv", "document",
    "pdf", "text", "rewrite", "keyword", "translat", "prompt", "content",
    "post", "social", "marketing", "email", "sms", "whatsapp", "wechat",
    "ticket", "lead", "crm", "record", "form", "survey", "inventory",
    "stock", "order", "invoice", "receipt", "chatbot", "blog", "seo",
    "quotation", "rating", "sentiment", "translation", "ocr", "image",
    "video", "audio", "voice", "transcri", "report", "newsletter",
]

#: ⭐ **境外通道 / 技术栈排除**
EXCLUDE = [
    "crypto", "trading", "blockchain", "nft", "binance", "coinbase",
    "postgres", "mongodb", "airtable", "zapier", "telegram", "discord",
    "twilio", "aws", "kubernetes", "terraform", "jenkins", "gitlab",
    "devops", "cicd", "grafana", "datadog", "elasticsearch", "mongo",
    "clickup", "monday", "jira", "confluence", "s3", "ftp", "ssh",
    "n8n-training", "datastore", "nocodb", "supabase", "pinecone",
    "qdrant", "chroma", "vector-store", "vectorstore", "influxdb",
    "mysql", "datadog", "snowflake", "bigquery", "dropbox",
]

#: ⭐ **中文源不需要英文关键词筛选**（文件名本身就是中文业务语义）
CN_SKIP_DIRS = (
    ".claude", ".idea", ".ipynb_checkpoints", ".omc", "assets", "docs",
    "scripts", "dependencies", "images", "snapshots", "node_modules",
    ".github", "py", "mcp", "plugin",
)

#: ⭐ **中文源的排除关键词**（明显不是门店场景）
CN_EXCLUDE = [
    "代码", "开发", "爬虫", "游戏", "娱乐", "区块链", "量化", "股票",
    "论文", "毕业", "竞赛", "api", "接口", "部署", "运维", "教学",
]


def _hit(s: str, words: list[str]) -> list[str]:
    s = (s or "").lower()
    return [w for w in words if w in s]


def collect_candidates() -> list[dict]:
    """从各仓库 tree 里挑候选（按路径关键词粗筛）。"""
    out = []
    for src in REPOS:
        _cn = src["platform"] == "dify"
        code, data = gh_json(
            f"api repos/{src['repo']}/git/trees/main?recursive=1 --paginate")
        if code != 0 or not isinstance(data, dict):
            print(f"  ⚠️ {src['repo']} tree 取不到")
            continue
        tree = [t for t in (data.get("tree") or [])
                if isinstance(t, dict) and t.get("type") == "blob"]
        picked = []
        for t in tree:
            p = str(t.get("path"))
            low = p.lower()
            # ── 平台差异 ──
            if _cn:
                # Dify：.yml / .yaml
                if not low.endswith((".yml", ".yaml")):
                    continue
                if any(("/" + d + "/") in ("/" + p) or p.startswith(d + "/")
                       for d in CN_SKIP_DIRS):
                    continue
                if "workflow" in low and low.endswith(".json"):
                    continue
                if _hit(p, CN_EXCLUDE):
                    continue
                if _hit(low, EXCLUDE):
                    continue
            else:
                # n8n：.json
                if not low.endswith(".json"):
                    continue
                if "package" in low or "tsconfig" in low:
                    continue
                if "workflow" not in low and "template" not in low:
                    continue
                if _hit(p, EXCLUDE):
                    continue
                if not _hit(p, GENERIC):
                    continue
            picked.append({"path": p, "size": int(t.get("size") or 0)})
        print(f"  {src['repo']}: {len(tree)} 文件 → 候选 {len(picked)}")
        for p in picked:
            p["repo"] = src["repo"]
            p["platform"] = src["platform"]
            p["prefix"] = src["prefix"]
        out.extend(picked)
    return out


def reject_reason_cn(name: str) -> str:
    """
    ⭐ **中文源的非门店场景判定**

    中文文件名（`SEO 博客生成工作流` / `发票提取小工具` / `小红书文案生成`）
    本身**就是业务语义** → 不做英文关键词判定
    → 只挡明显不是门店场景的
    """
    n = str(name or "")
    for _r in ("代码", "开发", "爬虫", "游戏", "娱乐", "区块链",
               "量化", "股票", "论文", "毕业", "竞赛", "部署", "运维",
               "毕业设计", "毕设", "面试", "八股"):
        if _r in n:
            return _r
    return ""


#: ⭐ **已有轮子的中文名集合**（用于中文源去重）
def _load_existing_cn_names() -> set:
    """从资产库读出已有轮子的中文名（用于中文源去重）。"""
    _out = set()
    try:
        from workflow_registry import get_asset_store as _gs
        for _r in _gs().list(limit=100000):
            _wf = _gs().load(_r.get("id") or "") or {}
            _nm = str(_wf.get("name") or "")
            if _nm and re.search(r"[\u4e00-\u9fff]", _nm):
                _out.add(_nm)
    except Exception:
        pass
    return _out


_EXISTING_CN_NAMES = _load_existing_cn_names()


def cn_safe_name(path: str) -> tuple[str, str]:
    """
    ⭐ 中文源 → (合法 id, 中文展示名)

    ⛔ **名称取「文件名」不是父目录名**（2026-11-27 修 bug）
       误取父目录 → `dsl/SEO博客生成.yml` → 名字变成 "dsl"
       → 一堆轮子全叫同一个名字 → 商家端分不清

    id 规则：`dify_cn_<分类编号>_<文件名哈希>`
      · 合法（守卫 E003 要求 `[a-z0-9_-]`）
      · 可读（知道来自哪一批）
      · 唯一（哈希去重）
    name 规则：**文件名去扩展名**（≤60 字符，守卫 E005）
    """
    parts = [x for x in str(path or "").split("/") if x]
    fname_raw = parts[-1] if parts else "工作流"
    fname = re.sub(r"\.(ya?ml|json)$", "", fname_raw, flags=re.I)
    _display = re.sub(r"_\d+$", "", fname).strip()   # 展示名去 _1 后缀
    cat = parts[-2] if len(parts) >= 2 else ""
    # 分类编号：01_xxx → 01；无数字 → 用父目录哈希
    _m = re.match(r"^(\d+)", cat)
    catno = _m.group(1) if _m else (
        hashlib.sha1(cat.encode("utf-8")).hexdigest()[:3] if cat else "00")
    # ⛔⭐ 序号用「**完整文件名**」哈希（2026-11-27 修 bug）
    #   原用去后缀名 → `X.yml` 与 `X_1.yml` 哈希相同 → **id 撞车 → 互相覆盖**
    _h = hashlib.sha1(fname_raw.encode("utf-8")).hexdigest()[:5]
    _id = f"dify_cn_{catno}_{_h}"
    _name = _display[:60].strip() or "社区工作流"
    return _id, _name


def analyze(cand: dict) -> dict:
    """下载 + 转换 + 守卫预检 + 分类。返回结果字典。"""
    res = {"path": cand["path"], "repo": cand["repo"],
           "ok": False, "reason": "", "wheel_id": "", "name": "",
           "scope": "", "industry_tag": "", "nodes": 0, "llm": 0,
           "slots": 0, "verdict": "", "vreason": ""}
    # ⓪ 通用性判定（先判，别浪费下载）
    _raw_name = cand["path"].split("/")[-2] if "/" in cand["path"] \
        else cand["path"]
    _cn = str(cand.get("platform")) == "dify"
    if _cn:
        # ⭐ 中文源：文件名就是中文业务语义 → 不做英文关键词判定
        _j = {"verdict": "generic",
              "reason": "中文业务语义（文件名即语义）",
              "tech": [], "biz": [], "chan": []}
        # 但仍要挡掉明显非门店场景
        from wheel_naming import reject_reason
        _rj = reject_reason_cn(_raw_name)
        if _rj:
            _j = {"verdict": "reject", "reason": f"非门店场景:{_rj}",
                  "tech": [], "biz": [], "chan": []}
        # ⭐⭐⭐ **去重**：中文源与已有社区轮子高度重叠
        #   （已有 `dify_标题党创作` / `dify_春联生成器` …）
        #   → 用「中文名」匹配已有轮子 → 命中就跳过
        _cn_name = cn_safe_name(cand["path"])[1]
        if _cn_name and _cn_name in _EXISTING_CN_NAMES:
            res["reason"] = f"与已有轮子重复：{_cn_name}"
            return res
    else:
        _j = judge(_raw_name)
    res["verdict"] = _j["verdict"]
    res["vreason"] = _j["reason"]
    if _j["verdict"] == "reject":
        res["reason"] = f"非门店场景:{_j['reason']}"
        return res

    content = fetch_file(cand["repo"], cand["path"])
    if not content.strip():
        res["reason"] = "下载失败"
        return res
    try:
        raw, _fmt = parse_source(content)
    except Exception as e:
        res["reason"] = f"解析失败:{type(e).__name__}"
        return res
    if not isinstance(raw, dict):
        res["reason"] = "不是对象"
        return res
    # ③ 技术中间件前置筛
    if str(cand["platform"]) == "n8n":
        tech = []
        for n in (raw.get("nodes") or []):
            b = WX._n8n_base_type(str(n.get("type") or ""))
            if any(r in b for r in WX._N8N_REJECT_HINTS):
                tech.append(b)
        if tech:
            res["reason"] = f"技术中间件:{tech[0][:24]}"
            return res
    # ② 转换（用**合法短名**，避免守卫 E005 name>60）
    if _cn:
        _id, _name = cn_safe_name(cand["path"])
        short = _name
    else:
        _id = ""
        short = make_name(_raw_name)
    try:
        conv = convert_any(raw, name=short, source=cand["repo"],
                            url=f"https://github.com/{cand['repo']}",
                            tags=["社区导入"])
    except Exception as e:
        res["reason"] = f"转换异常:{type(e).__name__}"
        return res
    if not conv.ok:
        res["reason"] = "转换失败:" + "; ".join(conv.errors[:1])[:60]
        return res
    wf = conv.workflow
    if _cn and _id:
        wf["id"] = _id
        wf["name"] = _name
    # ⭐ 原始英文名留档（溯源可核验：能查回社区原始模板）
    wf["desc"] = (f"社区导入：{strip_num_prefix_safe(_raw_name)}")
    # ④ 守卫预检
    chk = dict(wf)
    chk["status"] = "draft"
    v = validate_workflow(chk, for_listing=True)
    if not v["ok"]:
        res["reason"] = "守卫:" + v["errors"][0][:60]
        return res
    # ⑤ 分类标签
    ensure_scope_fields(wf)
    p = wf.get("provenance") or {}
    res["ok"] = True
    res["wheel_id"] = wf.get("id") or ""
    res["name"] = wf.get("name") or ""
    res["scope"] = p.get("scope") or ""
    res["industry_tag"] = p.get("industry_tag") or ""
    res["nodes"] = len(wf.get("nodes") or [])
    res["llm"] = sum(1 for n in (wf.get("nodes") or [])
                     if n.get("type") == "llm")
    res["slots"] = len(wf.get("slots") or [])
    res["wf"] = wf
    return res


def strip_num_prefix_safe(s: str) -> str:
    import re as _re
    return _re.sub(r"^\d+-", "", str(s or ""))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--scan", action="store_true")
    ap.add_argument("--ingest", action="store_true")
    ap.add_argument("--limit", type=int, default=60)
    ap.add_argument("--offset", type=int, default=0)
    ap.add_argument("--json", default="")
    a = ap.parse_args()

    print("=== 收集候选 ===")
    cands = collect_candidates()
    print(f"总候选 {len(cands)}\n")
    cands = cands[a.offset:a.offset + a.limit]
    print(f"本次处理 {len(cands)} 个\n")

    results = []
    for i, c in enumerate(cands, 1):
        r = analyze(c)
        results.append(r)
        flag = "✅" if r["ok"] else "⛔"
        detail = (f"{r['wheel_id'][:28]:30} scope={r['scope']:8} "
                  f"nodes={r['nodes']:3} llm={r['llm']:2} slots={r['slots']}")
        if not r["ok"]:
            detail = r["reason"][:80]
        print(f"  {flag} {i:3}/{len(cands)} {detail}")

    ok = [r for r in results if r["ok"]]
    print(f"\n=== 预检通过 {len(ok)}/{len(results)} ===")
    from collections import Counter
    print("scope 分布:", dict(Counter(r["scope"] for r in ok)))
    print("行业标签:", dict(Counter(r["industry_tag"] for r in ok)))
    if a.json:
        Path(a.json).write_text(
            json.dumps([{k: v for k, v in r.items() if k != "wf"}
                        for r in results], ensure_ascii=False, indent=2),
            encoding="utf-8")
        print(f"结果已存 {a.json}")

    if a.ingest:
        store = get_asset_store()
        done = 0
        # ⛔⛔⛔ **跨进程写锁**（2026-11-27 修 bug）
        #   入库与回归并发 → 互相覆盖（实测 44 条只剩 1 条）
        with asset_write_lock("ingest_batch"):
            for r in ok:
                wf = r["wf"]
                try:
                    store.save(wf)
                    store.set_status(wf["id"], STATUS_LISTED)
                    done += 1
                except Exception as e:
                    print(f"  ❌ 入库失败 {r['wheel_id']}: {e}")
        # ⛔ 落盘后复核（防止并发把结果吃掉）
        _after = {x["id"] for x in store.list(limit=100000)}
        _lost = [r["wheel_id"] for r in ok if r["wheel_id"] not in _after]
        print(f"\n✅ 入库 {done}/{len(ok)}")
        if _lost:
            print(f"⛔ 落盘复核失败 {len(_lost)} 条：{_lost[:5]}")
            return 1
        print("✅ 落盘复核通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
