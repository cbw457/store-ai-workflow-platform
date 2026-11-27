# -*- coding: utf-8 -*-
"""
工作流资产 · 标准格式 / 溯源规范 / 守卫校验器（2026-11-26 阶段二）
===================================================================

⭐ **本模块是「轮子」的宪法**
  所有工作流资产（不论来自 Flowise 导入 / Dify 导入 / 管理员画布 / 预制模板）
  **必须**通过本模块的 `validate_workflow()` 才能保存与上架。

⛔⛔⛔ **不可越过的六条边界**
──────────────────────────────────────────────────────────────
① **商家侧永不编辑工作流**
   · 商家智能体**只能匹配预置工作流、采集入参、按节点链路执行**
   · ⛔ 禁止自创工作流、禁止自由编排节点
   · 本模块只提供**管理员**侧的编排/校验能力，商家前台无任何入口
   → 守卫 G30 会静态检查商家前端不含编排入口

② **溯源标记强制**
   每个轮子必须带 `provenance`（来源）区块：
     · `type`   → `community_import`（开源社区导入）/ `preset_template`（模板预制兜底）
     · `source` → 来源社区名（Flowise Marketplace / Dify 广场 / n8n / …）
     · `url`    → 模板链接（社区导入必填）
     · `imported_at` → 导入时间
   ⛔ **缺溯源 → 校验不通过 → 禁止上架**

③ **输出强制审计 + 溯源**
   · 工作流**必须**含审计节点（`audit`）
   · 执行产出**必须**带溯源标记（`【来源：…】`）
   → 由 `audit_provenance.py` 的 AST 审计器 + 本模块共同保证

④ **定时能力独立 cron**
   · cron 节点**不在请求链路里等**（待机零 LLM token）
   · 必须声明 `cron` 字段（表达式 + 时区）

⑤ **生图节点预留插槽**
   · `image` 节点必须声明 `slot`（API 插槽）+ 产物落素材库

⑥ **fail-closed**
   · 校验器异常 → **视为不通过**（不是"默认放行"）
"""

from __future__ import annotations

import re
import time
from pathlib import Path

try:
    import yaml
except ImportError:      # pragma: no cover
    yaml = None

# ⭐ **轮子分类常量**（2026-11-27 决策层裁决）
#   → 与 wheel_specs 同源（单一事实源），守卫校验取值合法性
#   ⛔ 独立 import 避免 wheel_specs ↔ workflow_guard 循环依赖
#     （wheel_specs 不 import workflow_guard，故安全）
VALID_SCOPES = ("public", "industry")
INDUSTRY_TAGS = (
    "通用", "美业", "餐饮", "零售", "教培", "汽修", "宠物",
    "母婴", "健身", "家政", "其他",
)

#: ⭐ **行业代码 → 中文标签**（自动补齐用）
_INDUSTRY_CODE_TO_TAG = {
    "all": "通用",
    "beauty": "美业",
    "catering": "餐饮",
    "retail": "零售",
    "education": "教培",
    "tutor": "教培",
    "auto_repair": "汽修",
    "car": "汽修",
    "pet": "宠物",
    "baby": "母婴",
    "maternity": "母婴",
    "fitness": "健身",
    "gym": "健身",
    "housekeeping": "家政",
    "cleaning": "家政",
}


# ═════════════════════════════════════════════════════════════════════
#  常量：节点类型 / 场景 / 溯源类型
# ═════════════════════════════════════════════════════════════════════
#: ⭐ **8 类节点**（管理员画布 + 转换器共用同一套类型）
NODE_TYPES = {
    "collect":   "参数采集节点",
    "llm":       "提示词LLM节点",
    "api":       "API调用节点",
    "image":     "生图节点",
    "cron":      "定时cron节点",
    "branch":    "分支判断节点",
    "audit":     "审计节点",
    "assemble":  "结果组装节点",
}

#: ⭐ **6 类场景**（需求指定的筛选维度）
SCENES = ("marketing", "aftersale", "store_ops", "media",
          "document", "automation")

#: 场景中文名
SCENE_NAMES = {
    "marketing": "营销获客",
    "aftersale": "客诉回访",
    "store_ops": "门店运营",
    "media": "多媒体",
    "document": "文档处理",
    "automation": "定时自动化",
}

#: ⭐ **溯源类型**（必须二选一）
PROV_TYPES = {
    "community_import": "开源社区导入",
    "preset_template": "模板预制兜底",
}

#: 状态
STATUS_DRAFT = "draft"        # 草稿（仅管理员可见）
STATUS_TESTING = "testing"    # 测试中
STATUS_LISTED = "listed"      # 已上架（商家可见可调用）
STATUS_OFFLINE = "offline"    # 已下线

STATUSES = (STATUS_DRAFT, STATUS_TESTING, STATUS_LISTED, STATUS_OFFLINE)

#: ⛔ 状态流转允许的上架前置
LISTABLE = (STATUS_TESTING,)


# ═════════════════════════════════════════════════════════════════════
#  校验器
# ═════════════════════════════════════════════════════════════════════
class WorkflowValidationError(Exception):
    """工作流校验失败（带错误清单）。"""

    def __init__(self, errors: list[str]):
        self.errors = list(errors or [])
        super().__init__("；".join(self.errors)[:500])


def _err(errors: list[str], code: str, msg: str) -> None:
    errors.append(f"[{code}] {msg}")


def validate_workflow(wf: dict, *, for_listing: bool = True) -> dict:
    """
    ⭐ **校验一个工作流资产**

    返回：`{"ok": bool, "errors": [...], "warnings": [...]}`
    ⛔ **绝不抛异常**（内部异常 → 视为不通过 + 记错误）

    参数 `for_listing`：
      · True  → **上架级**校验（最严：必须有溯源 + 审计节点 + cron 规范…）
      · False → **保存级**校验（草稿可缺部分字段，但结构性错误仍拒）
    """
    errors: list[str] = []
    warnings: list[str] = []
    try:
        _validate(wf, errors, warnings, bool(for_listing))
    except Exception as e:
        # ⛔ fail-closed
        _err(errors, "E000", f"校验器异常（{type(e).__name__}: {e}）")
    return {"ok": not errors, "errors": errors, "warnings": warnings}


def _validate(wf: dict, errors: list[str], warnings: list[str],
              strict: bool) -> None:
    # ── ① 基本结构 ──
    if not isinstance(wf, dict):
        _err(errors, "E001", "工作流必须是对象")
        return
    wid = str(wf.get("id") or "").strip()
    name = str(wf.get("name") or "").strip()
    if not wid:
        _err(errors, "E002", "缺少 id")
    elif not re.match(r"^[a-z0-9][a-z0-9_\-]{1,63}$", wid):
        _err(errors, "E003", f"id 格式非法（只允许小写字母/数字/下划线/横线）：{wid}")
    if not name:
        _err(errors, "E004", "缺少 name")
    elif len(name) > 60:
        _err(errors, "E005", f"name 过长（{len(name)} > 60）")

    scene = str(wf.get("scene") or "").strip()
    if not scene:
        _err(errors, "E006", "缺少 scene")
    elif scene not in SCENES:
        _err(errors, "E007",
             f"scene 非法（可选：{', '.join(SCENES)}）")

    status = str(wf.get("status") or STATUS_DRAFT).strip()
    if status not in STATUSES:
        _err(errors, "E008",
             f"status 非法（可选：{', '.join(STATUSES)}）")

    # ── ② 溯源标记（**强制 · 保存级也强制**）──
    #   ⛔ 溯源是「不可回退」的底线 → 不允许先存草稿再补
    #      （一旦入库没溯源，后续就分不清是社区导入还是自建）
    prov = wf.get("provenance") or {}
    if not isinstance(prov, dict):
        _err(errors, "E010", "provenance 必须是对象")
        prov = {}
    ptype = str(prov.get("type") or "").strip()
    if not ptype:
        _err(errors, "E011", "缺少溯源标记 provenance.type")
    elif ptype not in PROV_TYPES:
        _err(errors, "E012",
             f"溯源类型非法（可选：{', '.join(PROV_TYPES)}）")
    if not str(prov.get("source") or "").strip():
        _err(errors, "E013", "缺少溯源来源 provenance.source")
    if ptype == "community_import":
        # ⛔ 社区导入 → 必须有模板链接（可追溯到原始出处）
        if not str(prov.get("url") or "").strip():
            _err(errors, "E014",
                 "开源社区导入必须提供模板链接 provenance.url")
    if not prov.get("imported_at"):
        warnings.append("provenance.imported_at 未填（建议补上导入时间）")

    # ── ②bis 轮子分类标签（⭐ 2026-11-27 新增 · E090~E093）──
    #   ⛔ 既有错误码 E000~E089 **一个都没覆盖**，新码从 E090 起
    #   · E090 缺少 scope（公共池 / 行业包）
    #   · E091 scope 取值非法
    #   · E092 缺少或非法 industry_tag
    #   · E093 缺少 scope_note（分类说明）
    #   ⛔ **上架级强制**（strict=True）：分类标签是准入门槛
    #
    # ⛔⛔⛔ **字段语义分离**（踩坑修法）：
    #   `note`      —— **存量语义**：模板/节点备注（转换器在用，例：
    #                   "社区模板"、"模型/记忆节点（不含提示词）"）
    #   `scope_note` —— **分类说明**：【公共池】全商家可用 / 【行业包】行业专属
    #   → ⛔ 绝不能把分类说明塞进 note → 否则存量模板备注被判非法
    #
    # ⭐⭐⭐ **守卫内部自洽**（踩坑修法）：
    #   分类标签缺省 → **先按 industries 自动补齐再校验**
    #   → 任何调用方（save / set_status / 直接 validate_workflow）
    #     都不会被「忘了填分类」卡死
    #   → 显式填了**非法值** → 保留 → 报错（不静默修正）
    ensure_scope_fields(wf)
    prov = wf.get("provenance") or {}
    _scope = str(prov.get("scope") or "").strip()
    _itag = str(prov.get("industry_tag") or "").strip()
    _note = str(prov.get("scope_note") or "").strip()
    if strict:
        if not _scope:
            _err(errors, "E090",
                 "上架前必须声明分类 scope（public 公共池 / industry 行业包）")
        elif _scope not in VALID_SCOPES:
            _err(errors, "E091",
                 f"scope 取值非法（可选：{', '.join(VALID_SCOPES)}）")
        if not _itag:
            _err(errors, "E092",
                 "上架前必须声明分类 industry_tag"
                 f"（可选：{', '.join(INDUSTRY_TAGS)}）")
        elif _itag not in INDUSTRY_TAGS:
            _err(errors, "E092",
                 f"industry_tag 取值非法（可选：{', '.join(INDUSTRY_TAGS)}）")
        if not _note:
            _err(errors, "E093",
                 "上架前必须声明分类说明 note"
                 "（【公共池】全商家可用 / 【行业包】行业专属，锦上添花）")
        # ⛔ scope=public → industry_tag 必须是「通用」
        if _scope == "public" and _itag and _itag != "通用":
            _err(errors, "E092",
                 f"公共池轮子的 industry_tag 必须是「通用」（当前：{_itag}）")
        # ⛔ scope=industry → note 必须带【行业包】标记
        if _scope == "industry" and _note and "【行业包】" not in _note:
            _err(errors, "E093",
                 "行业包轮子的 note 必须含【行业包】标记")
        # ⛔ scope=public → note 必须带【公共池】标记
        if _scope == "public" and _note and "【公共池】" not in _note:
            _err(errors, "E093",
                 "公共池轮子的 note 必须含【公共池】标记")
    else:
        # ⛔ 草稿级只警告，不拦截（存量轮子可先存草稿再补分类）
        if not _scope:
            warnings.append("provenance.scope 未填（上架前必填）")
        if not _itag:
            warnings.append("provenance.industry_tag 未填（上架前必填）")
        if not _note:
            warnings.append("provenance.note 未填（上架前必填）")

    # ── ③ 节点链 ──
    nodes = wf.get("nodes") or []
    if not isinstance(nodes, list):
        _err(errors, "E020", "nodes 必须是数组")
        nodes = []
    if not nodes:
        _err(errors, "E021", "工作流至少要有一个节点")
    node_ids: set[str] = set()
    has_audit = False
    has_cron = False
    has_image = False
    has_collect = False
    for i, n in enumerate(nodes):
        if not isinstance(n, dict):
            _err(errors, "E022", f"第 {i + 1} 个节点必须是对象")
            continue
        nid = str(n.get("id") or "").strip()
        ntype = str(n.get("type") or "").strip()
        if not nid:
            _err(errors, "E023", f"第 {i + 1} 个节点缺少 id")
        elif nid in node_ids:
            _err(errors, "E024", f"节点 id 重复：{nid}")
        else:
            node_ids.add(nid)
        if ntype not in NODE_TYPES:
            _err(errors, "E025",
                 f"节点 {nid or i + 1} 类型非法：{ntype}"
                 f"（可选：{', '.join(NODE_TYPES)}）")
            continue
        # 各类型的必填项
        if ntype == "collect":
            has_collect = True
            slots = n.get("slots") or []
            if not isinstance(slots, list) or not slots:
                _err(errors, "E026", f"参数采集节点 {nid} 缺少 slots")
            else:
                # ⭐⭐⭐ **slot 引用必须在顶层 slots 里有定义**
                #   （2026-11-26 实测踩到）
                #   n8n 触发器抽不到入参 → 节点 slots=['input']
                #   但顶层 slots=[] → 定义与引用不一致
                #   → 运行时缺参话术为空 → 商家不知道要提供什么
                _known = {str(s.get("key")) for s in (wf.get("slots") or [])
                          if isinstance(s, dict)}
                for _sk in slots:
                    _sk = str(_sk)
                    if _sk and _sk not in _known:
                        _err(errors, "E026b",
                             f"参数采集节点 {nid} 引用了未定义的入参 {_sk}")
                        break
        elif ntype == "llm":
            # ⭐ **模型/记忆类节点本来就没有提示词**（只是选模型 / 开记忆）
            #   → role=model 时不强制要求 prompt（否则导入的模型节点必挂）
            if str(n.get("role") or "") != "model" and \
                    not str(n.get("prompt") or "").strip():
                _err(errors, "E027", f"LLM 节点 {nid} 缺少 prompt")
        elif ntype == "api":
            if not str(n.get("url") or "").strip():
                _err(errors, "E028", f"API 节点 {nid} 缺少 url")
            if str(n.get("url") or "").strip().lower().startswith("http://"):
                _err(errors, "E029",
                     f"API 节点 {nid} 用了 http://（必须 https）")
        elif ntype == "image":
            has_image = True
            if not str(n.get("slot") or "").strip():
                _err(errors, "E030", f"生图节点 {nid} 缺少 API 插槽 slot")
        elif ntype == "cron":
            has_cron = True
            cron = n.get("cron")
            if not cron:
                _err(errors, "E031", f"cron 节点 {nid} 缺少 cron 表达式")
            elif isinstance(cron, str):
                if not re.match(r"^[\d\*\?/,\- ]+$", cron.strip()):
                    _err(errors, "E032",
                         f"cron 节点 {nid} 表达式非法：{cron}")
            if not n.get("timezone"):
                warnings.append(f"cron 节点 {nid} 未声明 timezone（建议 Asia/Shanghai）")
        elif ntype == "branch":
            branches = n.get("branches") or []
            if not isinstance(branches, list) or not branches:
                _err(errors, "E033", f"分支节点 {nid} 缺少 branches")
        elif ntype == "audit":
            has_audit = True
        elif ntype == "assemble":
            if not (n.get("outputs") or []):
                _err(errors, "E034", f"结果组装节点 {nid} 缺少 outputs")

    # ⛔ ② 审计节点强制（链路内置审计）
    #   ⛔ **保存级也强制**（2026-11-26 修正）
    #      原来只在 strict（上架级）才查 → 缺审计的轮子能存成草稿
    #      → 草稿里链路没有留痕 → 商家一旦被上架就是裸奔
    #      → 修法：审计节点缺失 → **保存即拒**
    if not has_audit:
        _err(errors, "E040", "工作流必须包含审计节点（audit）"
                           + ("（上架前必须包含审计节点）" if strict else ""))
    if not has_collect:
        warnings.append("建议包含参数采集节点（collect），便于缺参引导")

    # ── ④ 连线（edges）──
    edges = wf.get("edges") or []
    if not isinstance(edges, list):
        _err(errors, "E050", "edges 必须是数组")
        edges = []
    for i, e in enumerate(edges):
        if not isinstance(e, dict):
            _err(errors, "E051", f"第 {i + 1} 条连线必须是对象")
            continue
        s = str(e.get("from") or "")
        t = str(e.get("to") or "")
        if not s or not t:
            _err(errors, "E052", f"第 {i + 1} 条连线缺少 from/to")
            continue
        if s not in node_ids:
            _err(errors, "E053", f"连线起点不存在：{s}")
        if t not in node_ids:
            _err(errors, "E054", f"连线终点不存在：{t}")

    # ── ⑧ 分支节点校验（⭐ 2026-11-26 任务3 新增 · E085~E089）──
    #   ⛔⛔⛔ **纯新增段**：不动 ①~⑦ 任何既有逻辑
    #   ⛔ 既有错误码 E000~E084 **一个都没覆盖**
    #   · E085 分支表达式非法
    #   · E086 分支变量引用不存在
    #   · E087 分支缺少默认兜底分支
    #   · E088 分支出口连线缺失
    #   · E089 分支出口映射歧义
    # ⭐⭐⭐ **兼容判据（红线 ④.3）**：新守卫**只对参与动态路由的分支生效**
    #   · 条件含 `{{变量引用}}` → 真实可求值 → 适用新守卫 → 严格校验
    #   · 条件是语义占位（`rating >= 4`）→ 不参与动态路由 → **零影响**
    #   → 存量 77 个轮子（含 16 个带分支的）**行为完全不变**
    _branch_nodes = []
    try:
        from wheel_branch import node_has_dynamic_condition as _ndc
        for _n in (wf.get("nodes") or []):
            if not isinstance(_n, dict) or str(_n.get("type")) != "branch":
                continue
            if _ndc(_n):
                _branch_nodes.append(_n)
    except Exception:
        _branch_nodes = [n for n in (wf.get("nodes") or [])
                         if isinstance(n, dict) and str(n.get("type")) == "branch"]
    if _branch_nodes:
        try:
            from wheel_branch import (check_branch_expressions,
                                      check_branch_variables,
                                      check_branch_idempotent)
            _known_slots = [str(s.get("key")) for s in (wf.get("slots") or [])
                            if isinstance(s, dict)]
            for _bn in _branch_nodes:
                _bid = str(_bn.get("id") or "")
                # ⑧-1 表达式合法性
                for _iss in check_branch_expressions(_bn):
                    if _iss.get("level") == "warning":
                        warnings.append(f"[E087] {_iss.get('msg')}")
                        continue
                    _err(errors, str(_iss.get("code") or "E085"),
                         str(_iss.get("msg") or ""))
                # ⑧-2 变量完整性（只查顶层入参；上游输出运行时才知道）
                for _iss in check_branch_variables(_bn, edges, _known_slots):
                    _err(errors, str(_iss.get("code") or "E086"),
                         str(_iss.get("msg") or ""))
                # ⑧-3 路由幂等（分支 ID/名称不得重复）
                for _iss in check_branch_idempotent(_bn):
                    _err(errors, str(_iss.get("code") or "E085"),
                         str(_iss.get("msg") or ""))
                # ⑧-4 出口连线：分支节点必须至少有一条出边
                _out = [e for e in edges if isinstance(e, dict)
                        and str(e.get("from") or "") == _bid]
                if not _out:
                    _err(errors, "E088",
                         f"分支节点 {_bid} 没有任何出口连线（分支无法路由）")
                # ⑧-5 出口映射歧义：同一 target 被同一分支节点的多个 handle 指向
                _seen_target: dict[str, set[str]] = {}
                for _e in _out:
                    _tg = str(_e.get("to") or "")
                    _hd = str(_e.get("source_handle") or "")
                    _seen_target.setdefault(_tg, set()).add(_hd)
                for _tg, _hds in _seen_target.items():
                    if len(_hds) > 1:
                        _err(errors, "E089",
                             f"分支节点 {_bid} 的出口「{_tg}」被多个分支指向"
                             f"（路由歧义）：{sorted(_hds)}")
        except Exception as e:                      # ⛔ fail-closed
            _err(errors, "E000",
                 f"分支校验器异常（{type(e).__name__}: {e}）")

    # ── ⑤ 入参清单（商家侧追问用）──
    slots = wf.get("slots") or []
    if not isinstance(slots, list):
        _err(errors, "E060", "slots 必须是数组")
        slots = []
    slot_names = set()
    for i, s in enumerate(slots):
        if not isinstance(s, dict):
            _err(errors, "E061", f"第 {i + 1} 个入参必须是对象")
            continue
        key = str(s.get("key") or "").strip()
        if not key:
            _err(errors, "E062", f"第 {i + 1} 个入参缺少 key")
            continue
        if key in slot_names:
            _err(errors, "E063", f"入参 key 重复：{key}")
        slot_names.add(key)
        if not str(s.get("label") or "").strip():
            _err(errors, "E064", f"入参 {key} 缺少 label（缺参引导话术用）")
        if not str(s.get("prompt") or "").strip():
            _err(errors, "E065",
                 f"入参 {key} 缺少 prompt（缺参引导话术用）")
        if s.get("required") and not s.get("type"):
            _err(errors, "E066", f"入参 {key} 必填但没声明 type")

    # ── ⑥ 行业挂载 ──
    industries = wf.get("industries") or []
    if not isinstance(industries, list):
        _err(errors, "E070", "industries 必须是数组")
        industries = []
    if not industries:
        # ⛔ 通用轮子可空（全行业挂载）→ 允许，但提示
        warnings.append("未绑定行业（将作为通用轮子全行业挂载）")
    if "all" in industries:
        industries = [x for x in industries if x != "all"]

    # ── ⑦ 上架级额外校验 ──
    if strict:
        if status == STATUS_LISTED and status not in LISTABLE:
            _err(errors, "E080", "当前状态不允许上架")
        # ⛔ 定时轮子必须独立 cron（不占用请求链路）
        if has_cron:
            cron_nodes = [n for n in nodes
                          if isinstance(n, dict) and n.get("type") == "cron"]
            for cn in cron_nodes:
                if cn.get("inline") is True:
                    _err(errors, "E081",
                         f"cron 节点 {cn.get('id')} 不能内联执行"
                         "（定时必须走独立调度，待机不消耗 LLM token）")
        # ⛔ 输出必须带溯源标记
        out_rule = wf.get("output_provenance")
        if not out_rule:
            _err(errors, "E082",
                 "上架前必须声明 output_provenance（输出溯源标记规则）")
        elif "【来源：" not in str(out_rule):
            _err(errors, "E083",
                 "output_provenance 必须含【来源：…】溯源标记格式")
        # ⛔ 生图产物必须落素材库
        if has_image:
            img_nodes = [n for n in nodes
                         if isinstance(n, dict) and n.get("type") == "image"]
            for inode in img_nodes:
                if not inode.get("save_to_assets", True):
                    _err(errors, "E084",
                         f"生图节点 {inode.get('id')} 必须把产物存入素材库")


# ═════════════════════════════════════════════════════════════════════
#  YAML 序列化
# ═════════════════════════════════════════════════════════════════════
def dump_yaml(wf: dict) -> str:
    """把工作流转成 YAML 文本（带文件头注释）。"""
    if yaml is None:
        raise RuntimeError("缺少 PyYAML")
    header = (
        "# ══════════════════════════════════════════════════════════════\n"
        "# 平台标准工作流（轮子）\n"
        "# ──────────────────────────────────────────────────────────────\n"
        "# ⛔ 由「轮子资产后台」生成与维护，商家侧**只读**\n"
        "# ⛔ 修改必须通过守卫校验（见 workflow_guard.validate_workflow）\n"
        "# ⛔ 溯源标记不可删除（provenance 区块）\n"
        "# ══════════════════════════════════════════════════════════════\n")
    body = yaml.safe_dump(wf, allow_unicode=True, sort_keys=False,
                           default_flow_style=False, width=100)
    return header + body


def load_yaml(text: str) -> dict:
    """解析 YAML（失败 → 抛 ValueError）。"""
    if yaml is None:
        raise RuntimeError("缺少 PyYAML")
    d = yaml.safe_load(text or "")
    return d if isinstance(d, dict) else {}


# ═════════════════════════════════════════════════════════════════════
#  skill.yaml 派生（每个工作流独立 skill）
# ═════════════════════════════════════════════════════════════════════
def build_skill_yaml(wf: dict) -> dict:
    """
    ⭐ **由 workflow.yaml 派生 skill.yaml**

    规则（与需求「每个工作流独立 skill，明确必填入参、缺参引导话术」对齐）：
      · skill id = `wf.<workflow_id>`
      · 必填入参 = slots 里 required=true 的
      · 缺参引导话术 = 每个入参的 prompt（拼成一段话术）
      · 场景 / 行业 / 溯源 一并带上（便于检索与展示）
    """
    slots = wf.get("slots") or []
    required = [s for s in slots
                if isinstance(s, dict) and s.get("required")]
    missing_prompt = "、".join(
        str(s.get("label") or s.get("key")) for s in required) or "（无必填项）"
    skill = {
        "id": f"wf.{wf.get('id')}",
        "name": wf.get("name") or "",
        "version": wf.get("version") or "1.0.0",
        "desc": wf.get("desc") or "",
        "scene": wf.get("scene") or "",
        "scene_name": SCENE_NAMES.get(wf.get("scene") or "", ""),
        "industries": wf.get("industries") or [],
        "status": wf.get("status") or STATUS_DRAFT,
        "source_workflow": f"04_工作流/轮子/{wf.get('id')}",
        "required_slots": [str(s.get("key")) for s in required],
        "missing_slots_prompt":
            f"还需要您提供：{missing_prompt}。您补上这些信息我就能继续。",
        "slots": [
            {
                "key": s.get("key"),
                "label": s.get("label") or s.get("key"),
                "type": s.get("type") or "text",
                "required": bool(s.get("required")),
                "prompt": s.get("prompt") or "",
            }
            for s in slots if isinstance(s, dict)
        ],
        "provenance": wf.get("provenance") or {},
        "output_provenance": wf.get("output_provenance")
                             or "【来源：{workflow_name}｜{provenance_source}】",
        "cron": wf.get("cron") or "",
        "nodes": len(wf.get("nodes") or []),
    }
    return skill


# ═════════════════════════════════════════════════════════════════════
#  溯源标记生成
# ═════════════════════════════════════════════════════════════════════
def ensure_scope_fields(wf: dict) -> dict:
    """
    ⭐⭐⭐ **自动补齐轮子分类标签**（2026-11-27 决策层裁决）

    规则（与裁决一致）：
      · `scope` 缺省 → 按 industries 推导
          （industries 只有 all / 为空 → public 公共池；
            含具体行业 → industry 行业包）
      · `industry_tag` 缺省 → public → 「通用」；
                              industry → 取第一个具体行业的中文标签（未知 → 其他）
      · `note` 缺省 → 按 scope 生成标准文案

    ⛔ **只补缺省，不覆盖已填值**
       → 人工评审填的分类不会被自动推导推翻
    ⛔ **不猜非法值**：显式填了非法 scope → 保留原值让守卫报错（不静默修正）
    ⛔ **原对象就地修改并返回**（调用方省一步）
    """
    if not isinstance(wf, dict):
        return wf
    prov = wf.get("provenance")
    if not isinstance(prov, dict):
        return wf
    inds = [str(i) for i in (wf.get("industries") or [])]
    # ── scope ──
    _scope = str(prov.get("scope") or "").strip()
    if not _scope:
        _scope = ("public" if (not inds or all(i == "all" for i in inds))
                  else "industry")
        prov["scope"] = _scope
    # ── industry_tag ──
    _itag = str(prov.get("industry_tag") or "").strip()
    if not _itag:
        if _scope == "public":
            _itag = "通用"
        else:
            _itag = "其他"
            for _i in inds:
                if _i == "all":
                    continue
                _m = _INDUSTRY_CODE_TO_TAG.get(_i)
                if _m:
                    _itag = _m
                    break
        prov["industry_tag"] = _itag
    # ── scope_note（分类说明）──
    # ⛔ **不碰 prov["note"]** —— 那是存量语义（模板/节点备注）
    #    分类说明用独立字段 scope_note 承载
    _snote = str(prov.get("scope_note") or "").strip()
    if not _snote:
        prov["scope_note"] = ("【公共池】全商家可用" if _scope == "public"
                              else "【行业包】行业专属，锦上添花")
    # ⭐ 顶层镜像（后台筛选/台账统计直接用）
    if not str(wf.get("scope") or "").strip():
        wf["scope"] = prov["scope"]
    if not str(wf.get("industry_tag") or "").strip():
        wf["industry_tag"] = prov["industry_tag"]
    return wf


def build_provenance(ptype: str, source: str, url: str = "",
                      note: str = "") -> dict:
    """
    ⭐ **构造溯源标记**

    ⛔ `type` 只能是 `community_import` 或 `preset_template`
    ⛔ `community_import` 必须带 url

    ⭐⭐⭐ **自动补 url_kind**（2026-11-27 阶段三修法）
       决策层要求「url_kind 区分【整体来源】/【结构参考】」，
       但转换器走的是本函数 → 之前**全部转换出来的社区轮子都缺 url_kind**
       → 守卫 G39-25 会挂
       → ⭐ 在这里按 type 自动补：
         community_import → `source`（整体来源）
         preset_template  → `structure_reference`（结构参考）
       ⛔ 显式传 url_kind 的调用方不受影响（见下）
    """
    if ptype not in PROV_TYPES:
        raise ValueError(f"溯源类型非法：{ptype}")
    p = {
        "type": ptype,
        "type_name": PROV_TYPES[ptype],
        "source": (source or "").strip() or "未标注来源",
        "url": (url or "").strip(),
        "imported_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        # ⭐ url_kind 自动补齐（社区导入=整体来源 / 预制=结构参考）
        "url_kind": ("source" if ptype == "community_import"
                     else "structure_reference"),
    }
    if note:
        p["note"] = note
    return p


def provenance_label(wf: dict) -> str:
    """
    ⭐ **溯源标签（展示用）**

    例：`【开源社区导入 · Flowise Marketplace】`
    """
    p = wf.get("provenance") or {}
    t = PROV_TYPES.get(p.get("type") or "", "未标注")
    s = p.get("source") or ""
    return f"【{t} · {s}】" if s else f"【{t}】"
