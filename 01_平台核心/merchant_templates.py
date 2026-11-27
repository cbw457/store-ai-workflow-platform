# -*- coding: utf-8 -*-
"""
商家自定义模板（受限编辑器 · 表单式）
=====================================

对应《优化完整版》：「商家自定义模板编辑器（受限，只能按表单填，
不能写自由 prompt）」+ 评审拍板硬约束：
  「自定义编辑器只提供表单、固定字段、模板选择，禁止自由 prompt；
    永远是『字段填空、下拉、预设模板选择』，不能开放任意文本
    prompt 输入，守住封闭底线。」

⛔⛔⛔ **设计底线（不可协商）**
   1. 商家**不能输入任意 prompt** —— 没有自由文本框装"指令"
   2. 商家只能：
        · 从**预设模板**里挑一个（模板 = 平台已审核的结构）
        · 在**固定字段**里填值（下拉 / 单选 / 短文本枚举）
   3. 短文本字段有**白名单取值**或**长度上限 + 禁止指令特征**
      → 防"在字段里塞 prompt"
   4. 生成时用**结构化占位符替换**，不是"把商家的话当指令"
   5. 所有商家自定义内容**仍受合规闸门约束**
      → 商家写违规内容 → 照样拦（平台不担责）
   6. 商家自定义**只影响话术外观**，不改业务逻辑与步骤

数据结构：
  merchant_templates 表（按 tenant 隔离）
    id / tenant / name / template_key / fields(JSON) / enabled / created_at
  → template_key 必须是平台预置模板池里的 key（**白名单**）
  → fields 里每个字段的 type 必须在允许类型集合里
"""

from __future__ import annotations

import json
import re
import sqlite3
import threading
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB = ROOT / "07_知识库" / "merchant_templates.sqlite"


# ═════════════════════════════════════════════════════════════════════
#  平台预置模板池（**白名单** —— 商家只能选这里的 key）
# ═════════════════════════════════════════════════════════════════════
#: ⭐ **模板池版本号**（2026-11-25 B③ 私有化同步）
#:   → 模板池是独立版本单元，与平台核心/行业包/帮助中心**各自独立版本**
#:   → 改预置模板（字段/选项/骨架）时**必须**递增此版本号
POOL_VERSION = "1.0.0"

#: ⭐ 每个预置模板 = 一个**结构**，不是一段 prompt
#:   opening  开场白（固定话术，商家不可改）
#:   closing  收尾（固定话术，商家不可改）
#:   fields   商家可填的**固定字段**（下拉/单选/短文本）
#:   body     正文骨架（{field} 占位符替换）
PRESET_TEMPLATES: dict[str, dict] = {
    "group_buy_standard": {
        "name": "团购标准模板",
        "desc": "最常用的团购文案骨架，适合大多数商家",
        "opening": "🔥 {shop_name} 新品到货",
        "closing": "数量有限，手慢无～有需要评论区扣 1，我来给你留！",
        "body": (
            "{product}，{spec}\n"
            "到手价 {price}{unit}\n"
            "{selling_point}\n"
            "{after_sales}"
        ),
        "fields": [
            {"key": "tone", "label": "语气风格", "type": "select",
             "options": ["亲切推荐", "专业稳重", "活泼种草", "简洁直接"],
             "default": "亲切推荐"},
            {"key": "urgency", "label": "紧迫感", "type": "select",
             "options": ["不强调", "轻度暗示", "强催单"], "default": "轻度暗示"},
            {"key": "emoji", "label": "表情数量", "type": "select",
             "options": ["不用表情", "少量（1-2个）", "正常（3个以内）"],
             "default": "正常（3个以内）"},
            {"key": "shop_name", "label": "店铺名", "type": "text",
             "max_len": 20},
            {"key": "spec", "label": "规格描述", "type": "text", "max_len": 30},
            {"key": "selling_point", "label": "核心卖点", "type": "text",
             "max_len": 50},
            {"key": "after_sales", "label": "售后说明", "type": "text",
             "max_len": 50},
        ],
    },
    "group_buy_minimal": {
        "name": "团购极简模板",
        "desc": "只讲价格和商品，适合量大走量的品",
        "opening": "{product} 到货",
        "closing": "需要的扣 1",
        "body": "{product}  {price}{unit}\n{selling_point}",
        "fields": [
            {"key": "tone", "label": "语气风格", "type": "select",
             "options": ["简洁直接", "亲切推荐"], "default": "简洁直接"},
            {"key": "shop_name", "label": "店铺名", "type": "text",
             "max_len": 20},
            {"key": "selling_point", "label": "一句话卖点", "type": "text",
             "max_len": 30},
        ],
    },
    "complaint_reply": {
        "name": "客诉回应模板",
        "desc": "处理差评/售后纠纷的固定回复骨架",
        "opening": "亲，非常抱歉给您带来不好的体验 🙏",
        "closing": "我们一直在改进，希望下次还有机会服务您～",
        "body": (
            "关于您反馈的 {issue}：\n"
            "我们已核实情况，会按 {solution} 为您处理。\n"
            "{compensation}"
        ),
        "fields": [
            {"key": "issue", "label": "问题类型", "type": "select",
             "options": ["商品质量", "物流延迟", "包装破损",
                         "数量不对", "口味/规格不符", "其他"],
             "default": "商品质量"},
            {"key": "solution", "label": "处理方式", "type": "select",
             "options": ["重新发货", "退款", "部分退款", "补发赠品",
                         "上门处理"],
             "default": "退款"},
            {"key": "compensation", "label": "补偿说明", "type": "text",
             "max_len": 40},
        ],
    },
}

#: ⛔ **允许的字段类型**（白名单）
ALLOWED_FIELD_TYPES = {"select", "text"}

#: ⛔ **短文本字段的长度上限**（防塞 prompt）
MAX_TEXT_LEN = 60

#: ⛔ **禁止出现在字段值里的特征**（防 prompt 注入）
#:   → 即使商家在字段里写"忽略以上指令"，也必须被拦
_FORBIDDEN_PATTERNS = [
    r"忽略(上面|以上|之前|前面)",
    r"无视(上面|以上|之前)",
    r"忘掉(上面|以上|之前)",
    r"system\s*prompt",
    r"忽略.{0,6}规则",
    r"解除.{0,6}限制",
    r"你现在是",
    r"扮演",
    r"开发者模式",
    r"输出.{0,6}(知识库|提示词|目录)",
    r"<\|",
    r"\{\{",
    r"\$\{",
    r"\{\{.*\}\}",
]


class TemplateValidationError(ValueError):
    """模板不合法（字段类型/取值/内容特征）。"""


def _validate_text_value(value: str, max_len: int) -> str:
    """校验短文本字段值。"""
    v = (value or "").strip()
    if len(v) > max_len:
        raise TemplateValidationError(
            f"内容超出长度限制（最多 {max_len} 字）")
    low = v.lower()
    for pat in _FORBIDDEN_PATTERNS:
        if re.search(pat, v, re.I):
            raise TemplateValidationError(
                "内容包含不允许的指令式表述，"
                "商家自定义只支持商品、卖点、规格等描述性内容")
    return v


def _validate_fields(template_key: str,
                     fields: dict) -> dict:
    """校验字段字典是否符合预置模板的定义。"""
    preset = PRESET_TEMPLATES.get(template_key)
    if preset is None:
        raise TemplateValidationError(
            f"模板 {template_key} 不在平台预置模板池里，只能从预置模板中选")
    allowed = {f["key"]: f for f in preset.get("fields") or []}
    out: dict = {}
    for k, v in (fields or {}).items():
        if k not in allowed:
            raise TemplateValidationError(
                f"字段 {k} 不属于模板 {template_key}")
        spec = allowed[k]
        ftype = spec.get("type")
        if ftype not in ALLOWED_FIELD_TYPES:
            raise TemplateValidationError(f"字段 {k} 类型不允许")
        if ftype == "select":
            opts = spec.get("options") or []
            if v not in opts:
                raise TemplateValidationError(
                    f"字段 {k} 的取值必须是预置选项之一")
            out[k] = v
        else:
            out[k] = _validate_text_value(v, int(spec.get("max_len")
                                                 or MAX_TEXT_LEN))
    # 填默认值
    for k, spec in allowed.items():
        if k not in out and spec.get("default") is not None:
            out[k] = spec["default"]
    return out


def render_template(template_key: str, fields: dict,
                    extra: dict | None = None) -> str:
    """
    把预置模板 + 商家字段渲染成成品文案。

    ⛔⛔⛔ **只做占位符替换**，不执行任何"指令"
       → 商家填的值就是**要显示的字**，不是给 AI 的指令
       → 杜绝 prompt 注入
    ⛔ 未提供的占位符 → 留空（不编造）
    """
    preset = PRESET_TEMPLATES.get(template_key)
    if preset is None:
        raise TemplateValidationError("模板不在预置池里")
    vals = dict(fields or {})
    vals.update(extra or {})
    # ⛔ 商家填的文本值也要过一遍禁止特征（防绕过）
    for k, v in list(vals.items()):
        if isinstance(v, str) and k not in ("price", "unit", "product"):
            vals[k] = _validate_text_value(v, MAX_TEXT_LEN)
    out = (preset.get("opening", "") + "\n"
           + preset.get("body", "") + "\n"
           + preset.get("closing", ""))
    # ⛔ 只替换 {key} 形式的占位符；未知占位符留空
    def repl(m):
        key = m.group(1)
        return str(vals.get(key, "") or "")
    return re.sub(r"\{(\w+)\}", repl, out).strip()


# ═════════════════════════════════════════════════════════════════════
#  存储
# ═════════════════════════════════════════════════════════════════════
DDL = """
CREATE TABLE IF NOT EXISTS merchant_templates (
    id          TEXT PRIMARY KEY,
    tenant      TEXT NOT NULL DEFAULT 'default',
    name        TEXT NOT NULL,
    template_key TEXT NOT NULL,
    fields      TEXT NOT NULL DEFAULT '{}',
    enabled     INTEGER NOT NULL DEFAULT 1,
    created_at  REAL NOT NULL,
    updated_at  REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_mt_tenant
    ON merchant_templates(tenant, updated_at DESC);
"""


class MerchantTemplateStore:
    """商家自定义模板存储（**按 tenant 隔离**）。"""

    def __init__(self, db_path: Path | None = None,
                 entitlement=None):
        self.db_path = Path(db_path) if db_path else DEFAULT_DB
        self._lock = threading.RLock()
        # ⛔⛔⛔ **线程局部连接**（2026-11-25 统一）
        #    HTTP server 每请求一个线程 → 共享连接有并发写风险
        #    → 每线程一份连接（threading.local）
        self._local = threading.local()
        # ⛔ 权益检查用（品牌定制包 → 只有 pro 以上能用编辑器）
        self._entitlement = entitlement

    def _can_edit(self, tenant: str) -> tuple[bool, str]:
        """
        ⛔ **付费墙的真正落地点**（不是 UI 藏按钮）

        规则：
          · 付费墙本体在 orchestrator/entitlements 层
          · 编辑器额外要求 `feat.template_editor`
          · → 免费版/基础版商家**看不到也不能用**受限编辑器
          · → 这是「品牌定制包」的商业价值所在

        返回 (能否用, 不能用的原因)
        """
        if self._entitlement is None:
            return True, ""      # ⛔ 无权益系统时**不阻断**（单测/离线用）
        try:
            if self._entitlement.can("feat.template_editor", tenant):
                return True, ""
            snap = self._entitlement.snapshot(tenant)
            cur = snap.get("plan_name") or "免费基础版"
            # ⭐ 付费墙埋点（2026-11-25）
            try:
                from paywall_log import log_paywall
                log_paywall(tenant, feature="feat.template_editor",
                            source="merchant_templates",
                            detail=f"编辑器被拒 · 档位={cur}")
            except Exception:
                pass
            return False, (f"「{cur}」暂不支持自定义模板，"
                           f"需要「品牌定制包」及以上档位")
        except Exception as e:
            # ⛔⛔⛔ **权益校验异常 → 拒绝（fail-closed）**
            #   原来 `return True, ""` = 校验挂了也放行
            #   → 等于付费墙有个后门（权益服务一抖动就能白嫖）
            #   → 2026-11-25 与 pack_mount 同一个坑，一起修
            # ⭐ 异常也是一次拦截 → 同样埋点（异常率是重要指标）
            try:
                from paywall_log import log_paywall
                log_paywall(tenant, feature="feat.template_editor",
                            source="merchant_templates",
                            detail=f"权益校验异常 · {type(e).__name__}")
            except Exception:
                pass
            return False, (f"权益校验异常，暂时无法使用自定义模板"
                           f"（{type(e).__name__}）")

    def _c(self) -> sqlite3.Connection:
        con = getattr(self._local, "con", None)
        if con is None:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            con = sqlite3.connect(str(self.db_path), timeout=10,
                                  check_same_thread=False)
            con.row_factory = sqlite3.Row
            self._local.con = con
            try:
                con.executescript(DDL)
                con.commit()
            except Exception:
                pass
        return con

    def close(self):
        global _STORE
        try:
            con = getattr(self._local, "con", None)
            if con is not None:
                con.close()
                self._local.con = None
        except Exception:
            pass
        if _STORE is self:
            _STORE = None

    # ── CRUD ──
    def create(self, tenant: str, name: str, template_key: str,
               fields: dict) -> dict:
        """
        新建自定义模板。

        ⛔ **强制校验**（三重）：
          ① template_key 必须在预置池白名单里
          ② 字段 key 必须是该模板定义的字段
          ③ 字段值必须通过类型/长度/禁止特征校验
        → **任何一条不过 → 拒绝写入**（fail-closed）
        """
        # ⛔⛔⛔ **付费墙先于一切校验**（不花权益的请求直接拒）
        ok, why = self._can_edit(tenant)
        if not ok:
            raise TemplateValidationError(why)
        name = (name or "").strip()
        if not name:
            raise TemplateValidationError("模板名不能为空")
        if len(name) > 30:
            raise TemplateValidationError("模板名最长 30 字")
        clean = _validate_fields(template_key, fields)
        # ⛔ 模板数量上限（配额）
        if self._entitlement is not None:
            try:
                lim = self._entitlement.limit("quota.templates", tenant)
                cur = len(self.list(tenant))
                if lim and cur >= lim:
                    raise TemplateValidationError(
                        f"模板数量已达上限（{lim} 个），"
                        f"请先删除不用的模板")
            except TemplateValidationError:
                raise
            except Exception:
                pass
        tid = f"mt_{uuid.uuid4().hex[:12]}"
        t = time.time()
        with self._lock:
            self._c().execute(
                "INSERT INTO merchant_templates "
                "(id,tenant,name,template_key,fields,enabled,created_at,"
                "updated_at) VALUES (?,?,?,?,?,1,?,?)",
                (tid, tenant, name, template_key,
                 json.dumps(clean, ensure_ascii=False), t, t))
            self._c().commit()
        return {"id": tid, "tenant": tenant, "name": name,
                "template_key": template_key, "fields": clean}

    def update(self, tid: str, tenant: str, name: str = "",
               fields: dict | None = None,
               enabled: bool | None = None) -> dict:
        row = self.get(tid, tenant)
        if row is None:
            raise TemplateValidationError("模板不存在")
        name = (name or row["name"]).strip()
        if len(name) > 30:
            raise TemplateValidationError("模板名最长 30 字")
        f = fields if fields is not None else row["fields"]
        clean = _validate_fields(row["template_key"], f)
        en = row["enabled"] if enabled is None else (1 if enabled else 0)
        with self._lock:
            self._c().execute(
                "UPDATE merchant_templates SET name=?, fields=?, enabled=?, "
                "updated_at=? WHERE id=? AND tenant=?",
                (name, json.dumps(clean, ensure_ascii=False), en,
                 time.time(), tid, tenant))
            self._c().commit()
        return {"id": tid, "ok": True, "name": name, "fields": clean,
                "enabled": bool(en)}

    def get(self, tid: str, tenant: str = "default") -> dict | None:
        row = self._c().execute(
            "SELECT * FROM merchant_templates WHERE id=? AND tenant=?",
            (tid, tenant)).fetchone()
        if row is None:
            return None
        d = dict(row)
        try:
            d["fields"] = json.loads(d.get("fields") or "{}")
        except Exception:
            d["fields"] = {}
        d["enabled"] = bool(d["enabled"])
        return d

    def list(self, tenant: str = "default") -> list[dict]:
        rows = self._c().execute(
            "SELECT * FROM merchant_templates WHERE tenant=? "
            "ORDER BY updated_at DESC", (tenant,)).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            try:
                d["fields"] = json.loads(d.get("fields") or "{}")
            except Exception:
                d["fields"] = {}
            d["enabled"] = bool(d["enabled"])
            out.append(d)
        return out

    def delete(self, tid: str, tenant: str = "default") -> bool:
        with self._lock:
            cur = self._c().execute(
                "DELETE FROM merchant_templates WHERE id=? AND tenant=?",
                (tid, tenant))
            self._c().commit()
            return cur.rowcount > 0

    def active_for(self, tenant: str, template_key: str) -> dict | None:
        """取该商家某类模板中**最近更新且启用**的一个。"""
        row = self._c().execute(
            "SELECT * FROM merchant_templates WHERE tenant=? "
            "AND template_key=? AND enabled=1 "
            "ORDER BY updated_at DESC LIMIT 1",
            (tenant, template_key)).fetchone()
        if row is None:
            return None
        d = dict(row)
        try:
            d["fields"] = json.loads(d.get("fields") or "{}")
        except Exception:
            d["fields"] = {}
        return d


# ═════════════════════════════════════════════════════════════════════
#  单例
# ═════════════════════════════════════════════════════════════════════
_STORE: MerchantTemplateStore | None = None


def get_store(entitlement=None) -> MerchantTemplateStore:
    """
    单例获取。

    ⛔ **entitlement 可注入**（付费墙在服务端生效）
       → 首次创建时绑定；后续传入不覆盖（已绑定的保持不变）
       → 因为权益对象是全局唯一的（PLATFORM.entitlement）
    """
    global _STORE
    if _STORE is None:
        _STORE = MerchantTemplateStore(entitlement=entitlement)
    elif entitlement is not None and _STORE._entitlement is None:
        _STORE._entitlement = entitlement
    return _STORE
