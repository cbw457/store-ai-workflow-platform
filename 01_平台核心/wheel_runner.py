# -*- coding: utf-8 -*-
"""
轮子执行引擎（2026-11-26 阶段四）
=================================

⭐ **本模块是「商家请求 → 轮子执行」的主链路**
  商家请求 → 三级匹配命中预置轮子 → 校验必填入参 → **按节点顺序串行执行**

⛔⛔⛔ **七条不可越过的底层规则**
──────────────────────────────────────────────────────────────
① **禁止自创工作流 / 禁止自由编排节点**
   → 本引擎**只执行**库里已上架的预置轮子
   → 商家输入**永远不会**变成新节点
   → 无匹配 → 由调用方上报需求看板（**不现场编造流程**）

② **禁止模型编造参数**
   → 缺参 → **用预置话术追问**（`skill.yaml.missing_slots_prompt`）
   → ⛔ 绝不让模型"猜"一个值填进去
   → 参数不齐 → **不进入执行**（直接返回追问）

③ **LLM 节点：灌入预置模板，禁止改写模板本身**
   → 模板 = `workflow.yaml` 里节点的 `prompt`
   → 只做**占位符替换**（`{{slot_key}}` ← 入参）
   → ⛔ 模型只负责"按模板执行"，不能改模板
   → 输出 → **送入审计拦截层**

④ **API 节点：占位地址 → 抛告警，不阻塞整条链路**
   → 真实地址 → 正常调用
   → 占位地址（`code://` / `plugin://` / `retrieval://` / `http://待配置`）
     → **记 warning + 跳过该节点** → 链路继续

⑤ **生图节点：产物自动存入租户素材库**
   → 调生图接口 → `AssetLibrary.add(tenant, {...})`
   → ⛔ 按**权威 tenant**存（不跨租户）

⑥ **cron 节点：写入独立调度器，待机零 LLM token**
   → 只登记任务，**不在链路里等**
   → 待机阶段不调模型 → 不消耗 token

⑦ **全链路强制审计 + 溯源 + 台账**
   → 每一步输出都过审计
   → 全程携带溯源标记
   → 执行日志落台账（`agent_runs` / `workflow_runs`）
"""

from __future__ import annotations

import json
import re
import threading
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

#: ⭐ **核心语义词**（每个词单独命中不算数，必须成组）
#: 用来判断"用户说的是不是这件事"，防止单词碰撞造成误命中
CORE_WORDS = (
    "朋友圈", "小红书", "抖音", "海报", "价目表", "社群", "欢迎语",
    "拼团", "接龙", "优惠券", "差评", "回访", "faq", "预约", "改期",
    "取消", "生日", "会员", "交接班", "排班", "库存", "复盘", "简报",
    "培训", "考核", "皮肤", "美甲", "美睫", "术后", "养护", "卡项",
    "客照", "菜品", "外卖", "套餐", "上新", "包间", "商品", "尺码",
    "复购", "唤醒", "聊天记录", "摘要", "润色", "excel", "名单",
    "协议", "文书", "短视频", "分镜", "配音", "配图", "vi", "节日",
    "营销方案", "营业",
)

#: ⭐ **强限定词**（渠道/载体类，命中即强信号）
#:   这些词一旦出现在用户输入里，且轮子名称/标签也含它
#:   → 基本可以确定"就是这件事"
STRONG_QUALIFIERS = (
    "朋友圈", "小红书", "抖音", "视频号", "快手", "海报", "价目表",
    "直播间", "公众号", "社群", "短信", "微信",
)

#: ⭐ **命中阈值**（低于此分视为无匹配 → 上报需求看板）
MATCH_THRESHOLD = 1.6

#: 占位地址特征（④ 规则）
PLACEHOLDER_URL_PREFIXES = (
    "code://", "plugin://", "retrieval://", "file://",
    "api://", "http://待配置", "local://", "http://待",
)

#: 模板占位符 `{{key}}`
_SLOT_RE = re.compile(r"\{\{\s*([A-Za-z0-9_\-]+)\s*\}\}")

#: 变量引用（社区模板里的 `{{#node.var#}}`）
_VAR_RE = re.compile(r"\{\{#?([A-Za-z0-9_\-]+)\.([A-Za-z0-9_\-]+)#?\}\}")


# ═════════════════════════════════════════════════════════════════════
#  执行结果
# ═════════════════════════════════════════════════════════════════════
def _branch_dynamic(node: dict) -> bool:
    """
    ⭐ **该分支节点是否参与「动态路由」**

    ⛔ 判据：条件里含 `{{变量引用}}` → 参与路由
       不含（语义占位）→ **不参与** → 存量行为完全一致
    """
    try:
        from wheel_branch import node_has_dynamic_condition
        return bool(node_has_dynamic_condition(node))
    except Exception:
        return False


class WheelRunResult:
    """一次轮子执行的结果。"""

    def __init__(self):
        self.ok: bool = False
        self.status: str = "init"        # init/need_slots/running/done/failed
        self.reply: str = ""
        self.missing_slots: list[dict] = []
        self.missing_prompt: str = ""
        self.outputs: dict = {}
        self.node_log: list[dict] = []
        self.warnings: list[str] = []
        self.errors: list[str] = []
        self.provenance: dict = {}
        self.audit: dict = {}
        self.asset_ids: list[str] = []
        self.cron_jobs: list[dict] = []
        self.asset_id: str = ""
        self.elapsed: float = 0.0
        # ⭐⭐⭐ **分支求值决策记录**（任务3 · 2026-11-26 新增）
        #   → 商家端可完整溯源：为什么走这条分支、哪些节点没执行
        self.branch_decisions: list[dict] = []

    def to_dict(self) -> dict:
        return {
            "ok": self.ok, "status": self.status, "reply": self.reply,
            "missing_slots": self.missing_slots,
            "missing_prompt": self.missing_prompt,
            "outputs": self.outputs, "node_log": self.node_log,
            "warnings": self.warnings, "errors": self.errors,
            "provenance": self.provenance, "audit": self.audit,
            "asset_ids": self.asset_ids, "cron_jobs": self.cron_jobs,
            "asset_id": self.asset_id, "elapsed": round(self.elapsed, 3),
        }


# ═════════════════════════════════════════════════════════════════════
#  入参校验（② 规则）
# ═════════════════════════════════════════════════════════════════════
def check_slots(skill: dict, inputs: dict) -> tuple[list[dict], str]:
    """
    ⭐ **校验必填入参**

    返回 `(缺失列表, 追问话术)`

    ⛔ **只认商家真的给了的值**
       → 空串 / None / 纯空白 = 缺失
       → ⛔ 绝不用模型猜的值填进来
    """
    slots = (skill or {}).get("slots") or []
    inputs = inputs or {}
    missing: list[dict] = []
    for s in slots:
        if not isinstance(s, dict) or not s.get("required"):
            continue
        key = str(s.get("key") or "")
        if not key:
            continue
        val = inputs.get(key)
        if val is None or not str(val).strip():
            missing.append({
                "key": key,
                "label": s.get("label") or key,
                "prompt": s.get("prompt") or f"请提供{s.get('label') or key}",
            })
    if not missing:
        return [], ""
    # ⭐ 追问话术：优先用 skill.yaml 的预置话术
    prompt = str((skill or {}).get("missing_slots_prompt") or "")
    if not prompt:
        labels = "、".join(m["label"] for m in missing)
        prompt = f"还需要您提供：{labels}。您补上这些信息我就能继续。"
    return missing, prompt


def render_prompt(template: str, inputs: dict, outputs: dict) -> str:
    """
    ⭐ **灌入预置模板**（③ 规则）

    ⛔ **只做占位符替换**，不改模板本身
    ⛔ 未提供的占位符 → 留原文（不编造）
    """
    if not template:
        return ""
    ctx = dict(inputs or {})
    ctx.update(outputs or {})

    def _rep(m):
        k = m.group(1)
        v = ctx.get(k)
        return str(v) if v is not None else m.group(0)

    out = _SLOT_RE.sub(_rep, template)
    # 社区模板的 `{{#node.var#}}` → 用输出替换（取不到就留原文）
    out = _VAR_RE.sub(
        lambda m: str((outputs or {}).get(m.group(2), m.group(0))), out)
    return out


# ═════════════════════════════════════════════════════════════════════
#  轮子匹配（① 规则的入口守卫）
# ═════════════════════════════════════════════════════════════════════
#: ⭐ **否定式正则**
#: ⛔⛔⛔ **「仅/只要/光/纯」是正向限定，不是否定**（2026-11-26 实测踩到）
#:   「只要文案」= 商家**要**文案 → 不能把「文案」当被否定词
#:   → 否则会拦掉所有文案类轮子 → 商家明确要的东西反而匹配不到
#:   → 只保留**真否定词**：不要 / 不用 / 不配 / 别 / 无需 / 不需要 / 不是
_NEGATIVE_RE = re.compile(
    r"(不要|不用|不配|别|无需|不需要|不是|不想要)\s*([^，。\n；;、,]{1,12})")


def _extract_negated_words(text: str) -> list[str]:
    """
    ⭐ **抽取被否定的词**

    「不要海报，只要文案」→ ["海报"]
    → 匹配时命中这些词的轮子**一律跳过**（否定式优先）
    """
    out: list[str] = []
    for m in _NEGATIVE_RE.finditer(text or ""):
        w = str(m.group(2) or "").strip()
        # ⛔ 去掉修饰前缀（「要」「想」「给我」等）
        w = re.sub(r"^(要|想|给我|帮我|发|写|做|用|配)+", "", w).strip()
        if len(w) >= 2:
            out.append(w)
    return out


def match_wheels(text: str, tenant: str = "", scene: str = "",
                 industries: list[str] | None = None,
                 limit: int = 5) -> list[dict]:
    """
    ⭐ **三级匹配轮子库**

    ⛔ **只返回库里已上架的预置轮子**
    ⛔ **不创建任何新工作流**（① 规则）

    匹配顺序（复用平台已有的三级匹配思路）：
      ① 关键词精确命中（名称 / 标签 / 别名）
      ② 场景 + 行业过滤后的**模糊命中**
      ③ 无命中 → 返回空（调用方上报需求看板）
    """
    from workflow_registry import get_asset_store, STATUS_LISTED
    try:
        store = get_asset_store()
        rows = store.list(scene=scene or "", industry="",
                          status=STATUS_LISTED, limit=10000)
    except Exception:
        return []

    # ⛔ 行业过滤（通用轮子 all 对所有行业生效）
    if industries:
        want = set(industries)
        rows = [r for r in rows
                if "all" in (r.get("industries") or [])
                or (set(r.get("industries") or []) & want)]

    t = (text or "").strip().lower()
    if not t:
        return []

    scored: list[tuple[float, dict]] = []
    # ⛔⛔⛔ **否定式必须优先**（2026-11-26 实测踩到）
    #   既有路由的 `_NEGATIVE_RE` 设计：商家说「不要海报，只要文案」
    #   → 表达的是**排除**某个意图
    #   → 轮子匹配若无视否定式 → 「只要文案」会把「朋友圈/海报」类轮子全部点亮
    #   → 直接破坏既有「否定式优先」基线（test_chat_agent 回归失败）
    #   → 修法：命中否定式时，**被否定的词对应的轮子一律不匹配**
    neg_words = _extract_negated_words(t)
    for r in rows:
        score = 0.0
        name = str(r.get("name") or "").lower()
        tags = [str(x).lower() for x in (r.get("tags") or [])]
        desc = str(r.get("desc") or "").lower()
        slots = " ".join(str(x).lower() for x in (r.get("required_slots") or []))

        # ① 名称完全命中
        if name and (name in t or t in name):
            score += 3.0
        # ② 标签命中
        for tg in tags:
            if tg and tg in t:
                score += 2.0
        # ②⭐ **限定词命中**（2026-11-26 实测踩到）
        #   「写条朋友圈文案」曾被 service_catalog 的「文案」抢走
        #   → 因为轮子名字里的「朋友圈」是**强限定词**，权重应高于泛词
        #   → 命中「朋友圈/小红书/抖音/海报」这类**渠道限定词** → 强信号
        for q in STRONG_QUALIFIERS:
            if q in t and q in (name + " " + " ".join(tags)):
                score += 2.6
                break
        # ③ 名称分词命中
        for w in re.split(r"[\s+、/（）()]+", name):
            if len(w) >= 2 and w in t:
                score += 0.8
        # ④ 描述/入参关键词弱命中
        if desc and any(len(w) >= 2 and w in t
                        for w in re.split(r"[\s+、，,]+", desc)):
            score += 0.4
        if slots and any(len(w) >= 2 and w in t
                         for w in re.split(r"[\s+、，,]+", slots)):
            score += 0.3
        # ⑤ 场景词命中（弱）
        sc = str(r.get("scene") or "")
        if sc and sc.lower() in t:
            score += 0.5
        # ⑥ ⭐ **核心语义词命中**（真正决定"是不是这件事"）
        #   ⛔ 2026-11-26 实测踩到：
        #      「帮我开发一个自动回复的小程序」曾命中「差评回复智能工作流」
        #      → 因为 "回复" 两个字撞上了 → **违反"无匹配就上报"的核心规则**
        #   → 修法：核心词必须**成组命中**（≥2 个核心词，或核心词 + 强限定词）
        core_hits = sum(1 for w in CORE_WORDS if w in t)
        if core_hits >= 2:
            score += 1.6 * min(core_hits, 3)
        elif core_hits == 1:
            # 单词命中**不加分**（防误命中）
            pass

        # ⛔ 否定式：该轮子的名称/标签命中了被否定的词 → **跳过**
        if neg_words:
            hay = name + " " + " ".join(tags)
            if any(nw and nw in hay for nw in neg_words):
                continue

        if score > 0:
            scored.append((score, r))

    scored.sort(key=lambda x: -x[0])
    out = []
    for sc, r in scored[:limit]:
        # ⛔ 低于阈值 → **视为无匹配**（不硬塞一个不相关的轮子）
        if sc < MATCH_THRESHOLD:
            break
        d = dict(r)
        d["_match_score"] = round(sc, 2)
        out.append(d)
    return out


# ═════════════════════════════════════════════════════════════════════
#  执行引擎
# ═════════════════════════════════════════════════════════════════════
class WheelRunner:
    """
    ⭐ **轮子执行器**

    ⛔ 只执行已上架的预置轮子（① 规则）
    ⛔ 串行执行节点，**不做并行**（链路有先后依赖）
    """

    def __init__(self, tenant: str = "", llm_gateway=None,
                 asset_library=None, cron_scheduler=None,
                 audit_fn=None, ledger=None):
        self.tenant = tenant
        self._llm = llm_gateway
        self._assets = asset_library
        self._cron = cron_scheduler
        # ⛔⛔⛔ **属性名不能叫 `_audit`**（2026-11-26 实测踩到）
        #   → 属性覆盖同名方法 → self._audit(...) 报
        #     'NoneType' object is not callable
        #   → 执行链路在最后一步崩掉（前面节点全跑完了）
        self._audit_fn = audit_fn
        self._ledger = ledger

    # ── 依赖（懒加载，避免循环 import）──
    def _gateway(self):
        if self._llm is None:
            from llm_gateway import get_gateway
            self._llm = get_gateway()
        return self._llm

    def _asset_lib(self):
        if self._assets is None:
            from base_modules import AssetLibrary
            self._assets = AssetLibrary()
        return self._assets

    def _cron_sched(self):
        if self._cron is None:
            from wheel_cron import get_cron_scheduler
            self._cron = get_cron_scheduler()
        return self._cron

    # ── 主入口 ──
    def run(self, asset_id: str, inputs: dict | None = None,
            *, session_id: str = "", strict_audit: bool = True) -> WheelRunResult:
        """
        ⭐ **执行一条轮子**

        流程：
          ① 取轮子（⛔ 不存在 / 未上架 → 拒绝）
          ② 读 skill.yaml → 校验必填入参（② 规则）
             ⛔ 缺参 → **直接返回追问**，不执行任何节点
          ③ 按节点顺序串行执行
          ④ 全链路审计 + 溯源 + 台账（⑦ 规则）
        """
        t0 = time.time()
        res = WheelRunResult()

        # ① 取轮子
        from workflow_registry import get_asset_store, STATUS_LISTED
        store = get_asset_store()
        wf = store.load(asset_id)
        if not wf:
            res.status = "failed"
            res.errors.append(f"轮子不存在：{asset_id}")
            res.elapsed = time.time() - t0
            return res
        # ⛔ 商家只能执行**已上架**的轮子
        if str(wf.get("status")) != STATUS_LISTED:
            res.status = "failed"
            res.errors.append(f"轮子未上架，不可执行：{asset_id}")
            res.elapsed = time.time() - t0
            return res

        skill = store.load_skill(asset_id) or {}
        prov = wf.get("provenance") or {}
        res.provenance = {
            "asset_id": asset_id,
            "asset_name": wf.get("name") or "",
            "type": prov.get("type") or "",
            "type_name": prov.get("type_name") or "",
            "source": prov.get("source") or "",
            "url": prov.get("url") or "",
            "url_kind": prov.get("url_kind") or "",
            "output_provenance": wf.get("output_provenance") or "",
        }

        # ② 校验必填入参（② 规则 —— 禁止模型编造参数）
        missing, ask = check_slots(skill, inputs or {})
        if missing:
            res.status = "need_slots"
            res.missing_slots = missing
            res.missing_prompt = ask
            res.reply = ask
            res.elapsed = time.time() - t0
            self._log_run(res, wf, session_id, "need_slots")
            return res

        # ③ 按节点顺序串行执行
        res.status = "running"
        inputs = dict(inputs or {})
        outputs: dict = {}
        nodes = wf.get("nodes") or []
        edges = wf.get("edges") or []
        # ⭐ 执行顺序：按 edges 拓扑排序（无环时）；有环/断链 → 按声明顺序兜底
        order = self._topo_order(nodes, edges)
        # ⭐⭐⭐ **分支路由（任务3 · 2026-11-26）**
        #   · 只有「带分支节点」的工作流才生效
        #   · 存量无分支轮子 → skip_set 恒为空 → **行为 100% 一致**（零变更）
        skip_set: set[str] = set()
        branch_decisions: list[dict] = []
        # ⭐ 节点类型表（跳过清单要排除 audit/assemble）
        _node_type_map = {
            str(n.get("id") or ""): str(n.get("type") or "")
            for n in (nodes or []) if isinstance(n, dict)}
        _has_branch = any(str(n.get("type") or "") == "branch"
                           for n in (nodes or []))
        for node in order:
            ntype = str(node.get("type") or "")
            nid = str(node.get("id") or "")
            # ⛔ **未命中分支的下游节点 → 直接跳过**（0 LLM / 0 API / 0 Token）
            #   ⚠️ **audit / assemble 永远不跳过**（合规底线：全程审计 + 结果组装）
            if nid in skip_set and ntype not in ("audit", "assemble"):
                res.node_log.append({"id": nid, "type": ntype,
                                     "status": "skipped",
                                     "detail": "分支未命中 → 跳过（未消耗任何 token）"})
                continue
            # ⭐ **给节点带上轮子 id**（cron 登记时要关联回轮子）
            #   ⛔ 2026-11-26 实测发现：不带 → 定时任务不知道该跑哪个轮子
            node["_asset_id"] = asset_id
            if ntype in ("collect",):
                outputs[nid] = {"slots": inputs}
                res.node_log.append({"id": nid, "type": ntype,
                                     "status": "ok", "detail": "入参已注入"})
                continue
            if ntype == "llm":
                self._run_llm(node, res, inputs, outputs, wf)
                continue
            if ntype == "api":
                self._run_api(node, res, inputs, outputs)
                continue
            if ntype == "image":
                self._run_image(node, res, inputs, outputs)
                continue
            if ntype == "cron":
                self._run_cron(node, res, inputs, outputs)
                continue
            if ntype == "branch":
                # ⭐⭐⭐ **真实条件求值**（任务3）
                #   ⛔ **兼容判据**：只有「条件含 {{变量引用}}」的分支才参与路由
                #      → 存量预制规格的条件是语义占位（`rating >= 4`）
                #      → 走**旧路径**（执行全部下游）→ 存量 77 个零影响
                #   ⛔ 旧路径 `_run_branch` **原样保留**，一行不改
                if _has_branch and _branch_dynamic(node):
                    _skipped = self._run_branch_eval(
                        node, res, inputs, outputs, edges, skip_set,
                        _node_type_map)
                    branch_decisions.append(_skipped)
                else:
                    # ⛔ 旧路径（保留原逻辑不动）
                    self._run_branch(node, res, inputs, outputs)
                continue
            if ntype == "audit":
                res.node_log.append({"id": nid, "type": ntype, "status": "ok",
                                     "detail": "已留痕"})
                continue
            if ntype == "assemble":
                self._run_assemble(node, res, inputs, outputs)
                continue
            # ⛔ 不认识的节点 → 跳过并告警（不编造行为）
            res.warnings.append(f"节点 {nid} 类型 {ntype} 未实现执行逻辑，已跳过")
            res.node_log.append({"id": nid, "type": ntype,
                                 "status": "skipped", "detail": "未实现"})

        res.outputs = outputs
        # ⭐ 分支决策落到结果（商家端可溯源）
        if branch_decisions:
            res.branch_decisions = branch_decisions

        # ④ 审计 + 溯源 + 台账（⑦ 规则）
        final_text = self._collect_text(outputs)
        res.reply = self._with_provenance(final_text, res.provenance)
        res.audit = self._audit(final_text, res, strict=strict_audit)
        res.ok = not res.errors
        res.status = "done" if res.ok else "failed"
        res.elapsed = time.time() - t0
        self._log_run(res, wf, session_id, res.status)
        return res

    # ── 节点：LLM（③ 规则）──
    def _run_llm(self, node: dict, res: WheelRunResult, inputs: dict,
                 outputs: dict, wf: dict) -> None:
        nid = str(node.get("id") or "")
        template = str(node.get("prompt") or "")
        label = str(node.get("label") or nid)
        # ⛔ 模型节点（role=model）本来就没模板 → 跳过，不编造
        if str(node.get("role") or "") == "model":
            res.node_log.append({"id": nid, "type": "llm", "status": "skipped",
                                 "detail": "模型节点（无模板）"})
            return
        if not template:
            res.warnings.append(f"LLM 节点「{label}」没有模板，已跳过")
            res.node_log.append({"id": nid, "type": "llm",
                                 "status": "skipped", "detail": "无模板"})
            return
        # ⭐ 灌入预置模板（只替换占位符，不改模板）
        user_text = render_prompt(template, inputs, outputs)
        system = ("你是门店经营助手。严格按用户消息中的要求执行，"
                  "只输出要求的内容，不要输出任何解释、说明或额外的话。")
        try:
            gw = self._gateway()
            out = gw.chat(self.tenant, system, user_text,
                          purpose=f"wheel:{wf.get('scene') or 'generic'}")
            text = str((out or {}).get("text") or "")
            outputs[nid] = {"text": text, "model": (out or {}).get("model", "")}
            res.node_log.append({"id": nid, "type": "llm", "status": "ok",
                                 "detail": f"输出 {len(text)} 字"})
        except Exception as e:
            res.errors.append(f"LLM 节点「{label}」执行失败：{e}")
            res.node_log.append({"id": nid, "type": "llm", "status": "failed",
                                 "detail": str(e)[:120]})

    # ── 节点：API（④ 规则）──
    def _run_api(self, node: dict, res: WheelRunResult, inputs: dict,
                 outputs: dict) -> None:
        nid = str(node.get("id") or "")
        label = str(node.get("label") or nid)
        url = str(node.get("url") or "")
        # ⭐ 占位地址 → 告警 + 跳过，**不阻塞整条链路**
        if not url or url.startswith(PLACEHOLDER_URL_PREFIXES):
            res.warnings.append(
                f"API 节点「{label}」地址为占位（{url or '空'}），已跳过，"
                f"请管理员在编排画布替换为真实地址")
            res.node_log.append({"id": nid, "type": "api",
                                 "status": "skipped", "detail": "占位地址"})
            outputs[nid] = {"skipped": True, "reason": "占位地址"}
            return
        # 真实地址 → 实际调用（带超时，失败不阻塞）
        try:
            import urllib.request
            body = json.dumps({"inputs": inputs,
                               "outputs": outputs}, ensure_ascii=False).encode("utf-8")
            method = str(node.get("method") or "POST").upper()
            req = urllib.request.Request(
                url, data=body if method == "POST" else None,
                headers={"Content-Type": "application/json"},
                method=method)
            with urllib.request.urlopen(req, timeout=20) as r:
                data = r.read().decode("utf-8", errors="replace")
            outputs[nid] = {"text": data[:4000]}
            res.node_log.append({"id": nid, "type": "api", "status": "ok",
                                 "detail": f"调用成功 {len(data)} 字节"})
        except Exception as e:
            # ⛔ API 失败**不阻塞**整条链路（只告警）
            res.warnings.append(f"API 节点「{label}」调用失败：{e}")
            res.node_log.append({"id": nid, "type": "api",
                                 "status": "failed", "detail": str(e)[:120]})
            outputs[nid] = {"error": str(e)[:200]}

    # ── 节点：生图（⑤ 规则）──
    def _run_image(self, node: dict, res: WheelRunResult, inputs: dict,
                   outputs: dict) -> None:
        nid = str(node.get("id") or "")
        label = str(node.get("label") or nid)
        slot = str(node.get("slot") or "image_default")
        prompt = str(node.get("prompt_prefix") or "")
        prompt = render_prompt(prompt, inputs, outputs) if prompt else ""
        # ⛔ 没有 prompt → 不生成（不编造画面描述）
        if not prompt:
            res.warnings.append(f"生图节点「{label}」没有提示词，已跳过")
            res.node_log.append({"id": nid, "type": "image",
                                 "status": "skipped", "detail": "无提示词"})
            outputs[nid] = {"skipped": True}
            return
        try:
            url = self._image_url()
            if not url:
                res.warnings.append(
                    f"生图节点「{label}」未配置生图接口，产物未生成")
                res.node_log.append({"id": nid, "type": "image",
                                     "status": "skipped",
                                     "detail": "未配置生图接口"})
                outputs[nid] = {"skipped": True, "prompt": prompt}
                return
            import urllib.request
            body = json.dumps({"prompt": prompt, "slot": slot},
                              ensure_ascii=False).encode("utf-8")
            req = urllib.request.Request(
                url, data=body,
                headers={"Content-Type": "application/json"}, method="POST")
            with urllib.request.urlopen(req, timeout=90) as r:
                data = json.loads(r.read().decode("utf-8", errors="replace"))
            url_out = str((data or {}).get("url") or "")
            # ⭐ 产物存入**租户素材库**
            asset_id = ""
            if self.tenant:
                try:
                    a = self._asset_lib().add(self.tenant, {
                        "kind": "image",
                        "title": f"{label}-{slot}",
                        "tags": ["轮子产物", slot],
                        "mime": "image/png",
                        "path": url_out,
                        "content": prompt[:2000],
                        "source": "wheel",
                        "ref_id": nid,
                    })
                    asset_id = str(a.get("id") or "")
                except Exception as e:
                    res.warnings.append(f"生图产物入素材库失败：{e}")
            if asset_id:
                res.asset_ids.append(asset_id)
            outputs[nid] = {"url": url_out, "asset_id": asset_id,
                            "prompt": prompt}
            res.node_log.append({"id": nid, "type": "image", "status": "ok",
                                 "detail": f"已生成并存素材库 {asset_id}"})
        except Exception as e:
            res.warnings.append(f"生图节点「{label}」执行失败：{e}")
            res.node_log.append({"id": nid, "type": "image",
                                 "status": "failed", "detail": str(e)[:120]})

    def _image_url(self) -> str:
        import os
        return (os.environ.get("WHEEL_IMAGE_API")
                or os.environ.get("IMAGE_API_URL") or "").strip()

    # ── 节点：cron（⑥ 规则）──
    def _run_cron(self, node: dict, res: WheelRunResult, inputs: dict,
                  outputs: dict) -> None:
        nid = str(node.get("id") or "")
        label = str(node.get("label") or nid)
        cron = str(node.get("cron") or "").strip()
        tz = str(node.get("timezone") or "Asia/Shanghai")
        if not cron:
            res.warnings.append(f"cron 节点「{label}」没有表达式，已跳过")
            res.node_log.append({"id": nid, "type": "cron",
                                 "status": "skipped", "detail": "无表达式"})
            return
        # ⭐ 写入独立调度器 → 链路**不等待**（待机零 token）
        try:
            job = self._cron_sched().register(
                name=f"{label}", cron=cron, timezone=tz,
                asset_id=str(node.get("_asset_id") or ""),
                node_id=nid, tenant=self.tenant,
                payload={"inputs": inputs})
            res.cron_jobs.append(job)
            outputs[nid] = {"cron": cron, "job_id": job.get("job_id", "")}
            res.node_log.append({"id": nid, "type": "cron", "status": "ok",
                                 "detail": f"已登记独立调度 {cron}"})
        except Exception as e:
            res.warnings.append(f"cron 节点「{label}」登记失败：{e}")
            res.node_log.append({"id": nid, "type": "cron",
                                 "status": "failed", "detail": str(e)[:120]})

    # ── 节点：分支 ──
    def _run_branch(self, node: dict, res: WheelRunResult, inputs: dict,
                    outputs: dict) -> None:
        nid = str(node.get("id") or "")
        branches = node.get("branches") or []
        outputs[nid] = {"branches": branches,
                        "selected": branches[0].get("name") if branches else ""}
        res.node_log.append({"id": nid, "type": "branch", "status": "ok",
                             "detail": f"分支 {len(branches)} 条（默认执行全部下游）"})

    # ── 节点：分支 · ⭐ 真实条件求值（任务3 · 2026-11-26）──
    def _run_branch_eval(self, node: dict, res: WheelRunResult,
                         inputs: dict, outputs: dict, edges: list[dict],
                         skip_set: set[str],
                         node_types: dict | None = None) -> dict:
        """
        ⭐⭐⭐ **分支节点真实条件动态求值**

        ⛔⛔⛔ **七条铁律（任务3 严格工程锁版）**
        ① 变量来源仅两类：顶层用户入参 + 上游已执行节点输出
        ② 只执行命中分支下游；未命中分支**整条跳过**
        ③ 多分支互斥：**仅第一条命中分支**执行
        ④ 无任何分支命中 → **强制走默认兜底分支**
        ⑤ 边界兜底：解析失败 / 变量缺失 / 语法非法 → **都不崩链**
        ⑥ 强制日志：原始表达式 + 变量快照 + 布尔结果 + 命中分支
                    + 跳过节点清单 + 失败原因
        ⑦ 性能：未命中分支 **0 LLM / 0 API / 0 Token**

        ⛔ **不改动存量逻辑**：老 `_run_branch` 原样保留，本方法只在
           「工作流含分支节点」时被调用。
        """
        nid = str(node.get("id") or "")
        try:
            from wheel_branch import evaluate_branch_node
            dec = evaluate_branch_node(
                node, edges, inputs, outputs,
                node_types=node_types)
        except Exception as e:                       # ⛔ 兜底：绝不崩链
            res.warnings.append(f"分支节点 {nid} 求值异常：{e}")
            res.node_log.append({"id": nid, "type": "branch",
                                 "status": "failed",
                                 "detail": f"求值异常（已降级）：{e}"[:160]})
            return {"node_id": nid, "error": str(e)[:160]}

        # ── ② 未命中分支 → 加入跳过集合 ──
        for sk in dec.skipped_nodes:
            skip_set.add(sk)

        # ── ⑥ 强制日志（完整六要素）──
        log = {
            "id": nid, "type": "branch",
            "status": "ok" if dec.reason == "ok" else "degraded",
            "detail": dec.log_line(),
            "branch": {
                "node_id": dec.node_id,
                "node_label": dec.node_label,
                "expressions": dec.expressions,
                "snapshots": dec.snapshots,
                "results": dec.results,
                "selected_id": dec.selected_id,
                "selected_name": dec.selected_name,
                "reason": dec.reason,
                "reason_detail": dec.reason_detail,
                "skipped_nodes": list(dec.skipped_nodes),
                "missing_vars": list(dec.missing_vars),
                "error_code": dec.error_code,
                "elapsed_ms": dec.elapsed_ms,
            },
        }
        res.node_log.append(log)

        # ── 分支节点输出（供下游引用）──
        outputs[nid] = {
            "branches": node.get("branches") or [],
            "selected": dec.selected_name,
            "selected_id": dec.selected_id,
            "reason": dec.reason,
            "results": list(dec.results),
        }
        # ── 告警（不中断）──
        if dec.reason in ("parse_error", "var_missing", "syntax_error"):
            res.warnings.append(
                f"分支节点 {nid} 条件求值降级（{dec.reason}）"
                f"：{dec.reason_detail} → 已走默认兜底分支")
        elif dec.reason == "no_match":
            res.warnings.append(
                f"分支节点 {nid} 无分支命中 → 走默认兜底分支"
                f"（{dec.selected_name}）")
        return log.get("branch", {})

    # ── 节点：结果组装 ──
    def _run_assemble(self, node: dict, res: WheelRunResult, inputs: dict,
                      outputs: dict) -> None:
        nid = str(node.get("id") or "")
        want = node.get("outputs") or ["result"]
        picked = []
        for w in want:
            if w in outputs:
                picked.append(outputs[w])
        outputs[nid] = {"outputs": picked, "names": list(want)}
        res.node_log.append({"id": nid, "type": "assemble", "status": "ok",
                             "detail": f"组装 {len(picked)} 项"})

    # ── 工具 ──
    @staticmethod
    def _topo_order(nodes: list[dict], edges: list[dict]) -> list[dict]:
        """按 edges 拓扑排序；断链/成环 → 退回声明顺序。"""
        by_id = {str(n.get("id") or ""): n for n in nodes if isinstance(n, dict)}
        if not edges:
            return list(nodes)
        indeg = {k: 0 for k in by_id}
        adj: dict[str, list[str]] = {k: [] for k in by_id}
        for e in edges:
            if not isinstance(e, dict):
                continue
            a, b = str(e.get("from") or ""), str(e.get("to") or "")
            if a in by_id and b in by_id:
                adj[a].append(b)
                indeg[b] += 1
        ready = [k for k, d in indeg.items() if d == 0]
        out: list[dict] = []
        seen = set()
        while ready:
            k = ready.pop(0)
            if k in seen:
                continue
            seen.add(k)
            out.append(by_id[k])
            for nx in adj[k]:
                indeg[nx] -= 1
                if indeg[nx] == 0:
                    ready.append(nx)
        if len(out) != len(by_id):
            # ⛔ 有环或断链 → 退回声明顺序（保证能跑完）
            return list(nodes)
        return out

    @staticmethod
    def _collect_text(outputs: dict) -> str:
        """把各节点输出拼成最终文本。"""
        parts: list[str] = []
        for k, v in (outputs or {}).items():
            if not isinstance(v, dict):
                continue
            t = str(v.get("text") or "")
            if t:
                parts.append(t.strip())
            elif isinstance(v.get("outputs"), list):
                for it in v["outputs"]:
                    if isinstance(it, dict) and it.get("text"):
                        parts.append(str(it["text"]).strip())
        return "\n\n".join(parts)

    @staticmethod
    def _with_provenance(text: str, prov: dict) -> str:
        """⭐ 全链路强制携带溯源标记（⑦ 规则）。"""
        tag = str((prov or {}).get("output_provenance") or "").strip()
        if not tag:
            tag = (f"【来源：{(prov or {}).get('asset_name', '')}｜"
                   f"{(prov or {}).get('source', '')}】")
        if not text:
            return tag
        return f"{text}\n\n{tag}"

    def _audit(self, text: str, res: WheelRunResult,
               strict: bool = True) -> dict:
        """
        ⭐ **审计拦截层**（⑦ 规则）

        ⛔ 复用平台既有的 `_audit_output`（同一套标准，不另起炉灶）
        ⛔ 拿不到 → **fail-closed**（视为不通过）
        """
        if self._audit_fn:
            try:
                return self._audit_fn(text, {"status": res.status},
                                     res.provenance)
            except Exception as e:
                return {"ok": False, "blocked": True,
                        "issues": [{"code": "audit_error",
                                    "detail": str(e)[:150]}],
                        "reason": "审计层异常（fail-closed）"}
        try:
            from chat_agent import ChatAgent
            ag = ChatAgent()
            return ag._audit_output(text, {"status": res.status}, res.provenance)
        except Exception as e:
            # ⛔ fail-closed
            return {"ok": False, "blocked": True,
                    "issues": [{"code": "audit_unavailable",
                                "detail": f"审计层不可用：{e}"}],
                    "reason": "审计层不可用（fail-closed）"}

    def _log_run(self, res: WheelRunResult, wf: dict, session_id: str,
                 status: str) -> None:
        """执行日志落台账（⑦ 规则）。"""
        try:
            from workflow_registry import get_asset_store
            get_asset_store()._c().execute(
                "INSERT INTO workflow_runs (id,ts,asset_id,tenant,mode,"
                "status,detail) VALUES (?,?,?,?,?,?,?)",
                (f"wfr_{int(time.time() * 1000000)}", time.time(),
                 str(wf.get("id") or ""), self.tenant, "merchant", status,
                 json.dumps({"node_log": res.node_log[:40],
                             "warnings": res.warnings[:10],
                             "errors": res.errors[:10],
                             "missing": res.missing_slots},
                            ensure_ascii=False)[:4000]))
            get_asset_store()._c().commit()
        except Exception:
            pass
        # ⛔ 失败不抛（台账故障不应阻断商家回复）
        if self._ledger:
            try:
                self._ledger(res, wf, session_id, status)
            except Exception:
                pass


# ═════════════════════════════════════════════════════════════════════
#  模块级入口
# ═════════════════════════════════════════════════════════════════════
_RUNNER_LOCK = threading.Lock()
_RUNNER: WheelRunner | None = None


def get_runner(tenant: str = "") -> WheelRunner:
    """取执行器（按租户缓存）。"""
    global _RUNNER
    if _RUNNER is None:
        with _RUNNER_LOCK:
            if _RUNNER is None:
                _RUNNER = WheelRunner(tenant=tenant)
    else:
        _RUNNER.tenant = tenant or _RUNNER.tenant
    return _RUNNER


def run_wheel(asset_id: str, inputs: dict | None = None, tenant: str = "",
              session_id: str = "") -> WheelRunResult:
    """⭐ **执行一条轮子**（对外唯一入口）。"""
    return get_runner(tenant).run(asset_id, inputs, session_id=session_id)


# ═════════════════════════════════════════════════════════════════════
#  LLM 语义匹配兜底（① 规则 —— 无匹配就上报，不能硬塞）
# ═════════════════════════════════════════════════════════════════════
#: ⭐ LLM 分类置信度门槛（**沿用平台既有范式**：宁可漏，不可错）
#:   router._llm_classify 用的是 0.75 → 轮子库保持一致
LLM_CONF_THRESHOLD = 0.85

#: ⭐ 给模型看的轮子清单（**只给名称 + 场景 + 简介**，不给实现细节）
def _catalog_text(rows: list[dict]) -> str:
    lines = []
    for r in rows:
        lines.append(
            f"- id={r.get('id')} | 名称：{r.get('name')} | "
            f"场景：{r.get('scene_name') or r.get('scene')} | "
            f"简介：{str(r.get('desc') or '')[:60]}")
    return "\n".join(lines)


def match_wheels_llm(text: str, tenant: str = "",
                     candidates: list[dict] | None = None) -> dict | None:
    """
    ⭐ **LLM 语义匹配**（字面匹配不足时的兜底）

    ⛔⛔⛔ **与平台既有三级匹配一致的纪律**
      · 置信度 < 0.75 → **直接拒绝**（宁可漏，不可错）
      · 模型返回不存在的 id → **绝不放行**
      · 模型不可用 → 返回 None（走上报，不硬塞）
    ⛔ **不新建工作流**：只能从**已上架**的候选里选
    """
    try:
        from llm_gateway import get_gateway
        gw = get_gateway()
    except Exception:
        return None

    if candidates is None:
        from workflow_registry import get_asset_store, STATUS_LISTED
        try:
            candidates = get_asset_store().list(status=STATUS_LISTED,
                                                limit=10000)
        except Exception:
            return None
    if not candidates:
        return None

    sys_p = (
        "你是商家经营工具的匹配器。给你一份「商家说的话」和一份「可用工作流清单」，"
        "判断商家的需求**是否明确对应**清单里的某一项。\n"
        "⛔ 如果商家说的是**清单里没有**的事（例如要开发新功能、要写程序），"
        "必须返回 matched=false。\n"
        "⛔ 不要因为用词相似就牵强匹配。\n"
        "⛔ 只能从清单里选 id，不得编造 id。\n"
        "⛔⭐ **清单里的工作流全是「生成/撰写/整理」类内容产出**。"
        "所以：\n"
        "   · 商家说「写/生成/做/来一条/帮我出」→ 才可能匹配\n"
        "   · 商家说「看/查/查看/多少/有没有/是不是/帮我导入/提醒我」"
        "→ **一律 matched=false**（那是查询/操作类，不是内容产出）\n"
        "   · 仅仅提到某个名词（如「库存」「客户分层」）**不等于**要生成该内容\n"
        "输出 JSON："
        '{"matched":true/false,"asset_id":"","confidence":0.0-1.0,'
        '"reason":"一句话理由","missing_slots":[]}'
    )
    usr_p = (f"可用工作流清单：\n{_catalog_text(candidates)}\n\n"
             f"商家说的话：{text}\n\n"
             f"请判断是否匹配。匹配的 confidence 给 0.75-1.0，"
             f"不确定给 0.5 以下。")
    try:
        v = gw.classify(tenant, sys_p, usr_p, purpose="wheel_match",
                        max_tokens=800)
    except Exception:
        return None
    if not v or not v.get("matched"):
        return None
    aid = str(v.get("asset_id") or "").strip()
    if not aid:
        return None
    # ⛔ 模型编了一个不存在的 id → 绝不放行
    valid = {str(r.get("id")) for r in candidates}
    if aid not in valid:
        return None
    try:
        conf = float(v.get("confidence") or 0)
    except (TypeError, ValueError):
        conf = 0.0
    if conf < LLM_CONF_THRESHOLD:
        return None
    row = next((r for r in candidates if str(r.get("id")) == aid), None)
    if row is None:
        return None
    out = dict(row)
    out["_match_score"] = round(conf, 2)
    out["_match_by"] = "llm"
    out["_match_reason"] = str(v.get("reason") or "")
    return out


def match_wheels_full(text: str, tenant: str = "",
                      scene: str = "",
                      industries: list[str] | None = None,
                      limit: int = 5,
                      use_llm: bool = True) -> list[dict]:
    """
    ⭐ **完整匹配（字面 + LLM 兜底）**

    流程：
      ① 字面匹配（免费、快）
      ② 字面不足（最高分 < 强阈值）→ LLM 语义匹配
      ③ 都没有 → **空列表** → 调用方上报需求看板
    """
    literal = match_wheels(text, tenant=tenant, scene=scene,
                           industries=industries, limit=limit)
    strong = [m for m in literal if m.get("_match_score", 0) >= 2.5]
    # ⭐ 字面**强命中**（≥2.5）→ 直接采信（不浪费一次模型调用）
    if strong or not use_llm:
        return literal
    # ⭐ 字面**弱命中** → 让 LLM 仲裁
    #   ⛔ 2026-11-26 实测踩到：
    #      「生成了个海报」字面命中「固定门店VI风格海报生成链」（标签"海报"撞上）
    #      → 但 LLM 明确判定**不匹配**（商家只是提到"海报"，没说要做海报）
    #   → 修法：**LLM 拒绝 → 字面结果也丢弃**（宁可漏，不可错）
    try:
        one = match_wheels_llm(text, tenant=tenant)
    except Exception:
        one = None
    if one:
        # ⛔ **去重**（LLM 与字面可能命中同一条）
        out = [one]
        seen_ids = {str(one.get("id"))}
        for m in literal:
            mid = str(m.get("id"))
            if mid in seen_ids:
                continue
            seen_ids.add(mid)
            out.append(m)
        return out
    # ⛔ LLM 也拒绝 → 字面弱命中**不可信** → 视为无匹配
    return []
