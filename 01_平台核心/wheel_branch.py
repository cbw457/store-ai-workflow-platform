# -*- coding: utf-8 -*-
"""
分支判断节点 · 真实条件求值引擎（2026-11-26 任务3）
======================================================

⭐ **本模块是「分支节点动态求值」的独立引擎**
  商家请求 → 命中轮子 → 按节点链执行 → **分支节点实时求值**
  → 只执行命中分支的下游 → 未命中分支**整条跳过**（0 LLM / 0 API / 0 Token）

⛔⛔⛔ **七条不可越过的底层规则（任务3 严格工程锁版）**
────────────────────────────────────────────────────────────────────────
① **变量来源仅两类**
   · 顶层用户入参变量（`inputs`）
   · 上游**已执行**节点的输出变量（`outputs`）
   ⛔ 禁止读取 / 创建 / 修改任何全局运行时变量

② **多分支互斥**
   · 仅第一条命中的分支执行
   · 无任何分支命中 → **强制走默认兜底分支**

③ **边界兜底（强制写死）**
   a. 条件表达式**解析失败** → 不报错、不中断 → 自动走默认分支 → 记录告警日志
   b. 判断变量**缺失 / 为空** → 不崩链 → 走默认分支 → 日志标注变量缺失
   c. 表达式**语法非法 / 符号错误** → 容错降级 → 正常结束工作流
      → 输出明确错误溯源日志

④ **强制日志规范（每次分支判断都要落地）**
   1. 原始条件表达式文本
   2. 所有参与计算变量的**实时快照值**
   3. 最终布尔判断结果
   4. 命中分支 ID / 名称
   5. 所有被跳过的节点 ID 清单
   6. 失败原因（解析异常 / 变量缺失 / 语法错误）

⑤ **性能（核心商业价值）**
   · 未命中分支：**0 LLM 调用、0 API 请求、0 Token 消耗**
   · 求值**同步、轻量**，不增加延时（不调模型！）

⑥ **兼容（绝对不破坏旧数据）**
   · 存量 77 个无分支轮子 → 执行逻辑 **100% 一致**
   · 旧版工作流无分支节点 → 自动跳过本模块逻辑，**零变更**
   · 只对「带有分支判断节点的新工作流」生效

⑦ **纯新增**
   · 本模块**不修改**四道守门体系、既有守卫 G1~G34、既有错误码 E000~E026b
   · 不修改 Flowise / Dify / n8n / Langflow 四格式转换器解析逻辑
   · 不修改提示词本地化规则、溯源标签、审计节点、语义占位规则
   · 不修改已入库 77 个轮子的任何结构 / 字段 / 绑定关系
   · industries 行业字段遗留问题保持 pending、不改动
"""

from __future__ import annotations

import re
import time

# ═════════════════════════════════════════════════════════════════════
#  常量
# ═════════════════════════════════════════════════════════════════════
#: ⭐ 分支求值失败原因枚举（新错误码体系见下）
REASON_PARSE_ERROR = "parse_error"      # 表达式解析失败
REASON_VAR_MISSING = "var_missing"      # 判断变量缺失 / 为空
REASON_SYNTAX_ERROR = "syntax_error"    # 语法非法 / 符号错误
REASON_NO_MATCH = "no_match"            # 无任何分支命中
REASON_OK = "ok"                        # 正常命中

#: ⭐⭐⭐ **新增业务错误码（分支求值专用）**
#:
#: ⛔⛔⛔ **红线 §0.3：新增编号顺延，禁止覆盖旧规则**
#:   既有错误码 E000~E026b / E027~E034 / E040~E066 / E070 / E080~E084
#:   **已被全部占用**（E027=LLM缺prompt / E028=API缺url / E029=cron / E030=…）
#:   → 分支求值的新错误码**只能从 E085 起**
ERR_E027 = "E085"   # 分支表达式非法（语法错误 / 括号不配平）
ERR_E028 = "E086"   # 分支变量引用不存在
ERR_E029 = "E087"   # 分支缺少默认兜底分支
ERR_E030 = "E088"   # 分支出口连线缺失
ERR_E031 = "E089"   # 分支出口映射歧义（同 target 多分支）

#: ⭐ 条件里允许引用的变量名正则
#:   允许：`{{slot_key}}` / `{{#node_id.var#}}` / `slot_key` / `node_id.var`
_VAR_TOKEN_RE = re.compile(
    r"\{\{\s*(?:#)?\s*([A-Za-z0-9_\-\u4e00-\u9fa5]+)"
    r"(?:\.([A-Za-z0-9_\-\u4e00-\u9fa5]+))?\s*(?:#)?\s*\}\}"
    r"|\b([A-Za-z0-9_\-\u4e00-\u9fa5]+)"
    r"(?:\.([A-Za-z0-9_\-\u4e00-\u9fa5]+))?\b"
)

#: ⭐ 布尔比较运算符（**长���优先**）
_COMPARATORS = [
    ("!=", "!="),
    (">=", ">="),
    ("<=", "<="),
    ("==", "=="),
    (">", ">"),
    ("<", "<"),
    ("=", "="),
]

#: ⭐ 逻辑运算符
_LOGICAL_AND = ("&&", "and", "且", "并且")
_LOGICAL_OR = ("||", "or", "或", "或者")
_LOGICAL_NOT = ("!", "not", "非")


# ═════════════════════════════════════════════════════════════════════
#  结果结构
# ═════════════════════════════════════════════════════════════════════
class BranchDecision:
    """
    ⭐ **一次分支判断的完整结果**（承载强制日志规范的全部要素）
    """

    def __init__(self):
        self.node_id: str = ""
        self.node_label: str = ""
        self.expressions: list[dict] = []     # 各分支的原始表达式文本
        self.snapshots: dict = {}            # 参与计算的变量实时快照
        self.results: list[bool] = []        # 各分支布尔结果
        self.selected_id: str = ""           # 命中分支 ID
        self.selected_name: str = ""         # 命中分支名称
        self.reason: str = REASON_OK         # 失败原因
        self.reason_detail: str = ""         # 失败详情
        self.skipped_nodes: list[str] = []   # 被跳过的节点 ID 清单
        self.missing_vars: list[str] = []    # 缺失的变量名
        self.error_code: str = ""            # E027~E030
        self.elapsed_ms: int = 0             # 求值耗时（性能观测）
        self.ts: float = time.time()

    def to_dict(self) -> dict:
        return {
            "node_id": self.node_id,
            "node_label": self.node_label,
            "expressions": self.expressions,
            "snapshots": self.snapshots,
            "results": self.results,
            "selected_id": self.selected_id,
            "selected_name": self.selected_name,
            "reason": self.reason,
            "reason_detail": self.reason_detail,
            "skipped_nodes": list(self.skipped_nodes),
            "missing_vars": list(self.missing_vars),
            "error_code": self.error_code,
            "elapsed_ms": self.elapsed_ms,
            "ts": self.ts,
        }

    def log_line(self) -> str:
        """⭐ **强制日志的一行式摘要**（商家端可读）"""
        return (
            f"[分支求值] 节点={self.node_id}({self.node_label}) "
            f"表达式={self.expressions} "
            f"变量快照={self.snapshots} "
            f"结果={self.results} "
            f"命中={self.selected_name!r}({self.selected_id}) "
            f"跳过节点={self.skipped_nodes} "
            f"原因={self.reason}"
            + (f"({self.reason_detail})" if self.reason_detail else "")
        )


# ═════════════════════════════════════════════════════════════════════
#  变量解析（① 规则：仅两类来源）
# ═════════════════════════════════════════════════════════════════════
def resolve_variable(name: str, sub: str, inputs: dict,
                     outputs: dict) -> tuple[bool, object]:
    """
    ⭐ **解析一个待判断变量**

    查找顺序（严格限定在允许的两类来源）：
      ① `outputs[node_id][sub]` —— 上游已执行节点的输出变量
      ② `outputs[node_id]` —— 上游节点整体输出
      ③ `inputs[key]` —— 顶层用户入参变量
      ④ `inputs[sub]` —— 顶层入参（当 name 本身是节点 id 时）

    返回 `(found, value)`
    """
    if name:
        # ① 上游节点输出变量
        if sub:
            node_out = outputs.get(name)
            if isinstance(node_out, dict) and sub in node_out:
                return True, node_out[sub]
            # ④ 入参里找 sub（node id 恰好是入参 key 的情况）
            if sub in (inputs or {}):
                return True, inputs[sub]
        else:
            # ② 上游节点整体输出
            if name in (outputs or {}):
                return True, outputs[name]
            # ③ 顶层用户入参
            if name in (inputs or {}):
                return True, inputs[name]
    return False, None


def extract_variables(expr: str,
                      template_only: bool = False) -> list[tuple[str, str]]:
    """
    ⭐ **从条件表达式里抽出所有待判断变量**

    参数 `template_only`：
      · False → 抽所有形似变量的词（含裸词）
      · True  → **只抽 `{{...}}` 模板引用**
        （裸词在比较右侧是**字面量**，不是变量 → 不能报「未定义变量」）

    返回 `[(name, sub), ...]`（去重、保持出现顺序）
    """
    out: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()
    if not expr:
        return out
    if template_only:
        for _m in re.finditer(
                r"\{\{\s*(?:#)?\s*([A-Za-z0-9_\-\u4e00-\u9fa5]+)"
                r"(?:\.([A-Za-z0-9_\-\u4e00-\u9fa5]+))?\s*(?:#)?\s*\}\}",
                str(expr)):
            _n = _m.group(1) or ""
            _s = _m.group(2) or ""
            if not _n:
                continue
            _low = _n.lower()
            if _low in ("and", "or", "not", "true", "false", "null", "none",
                        "是", "否", "且", "或", "非", "并且", "或者"):
                continue
            _key = (_n, _s)
            if _key not in seen:
                seen.add(_key)
                out.append(_key)
        return out
    # 去掉字符串字面量（避免把 "abc" 当变量）
    _clean = re.sub(r"'[^']*'|\"[^\"]*\"", " ", str(expr))
    for m in _VAR_TOKEN_RE.finditer(_clean):
        name = m.group(1) or m.group(3) or ""
        sub = m.group(2) or m.group(4) or ""
        if not name:
            continue
        # 跳过纯关键字（运算符、逻辑词等）
        low = name.lower()
        if low in ("and", "or", "not", "true", "false", "null", "none",
                   "是", "否", "且", "或", "非", "并且", "或者"):
            continue
        # ⭐ **过滤纯数字**（2026-11-26 实测踩到）
        #   `{{score}} >= 60` → "60" 被当成变量 → 变量缺失误报
        if re.fullmatch(r"-?\d+(\.\d+)?", name):
            continue
        key = (name, sub)
        if key not in seen:
            seen.add(key)
            out.append(key)
    return out


# ═════════════════════════════════════════════════════════════════════
#  表达式求值（③ 规则：容错降级）
# ═════════════════════════════════════════════════════════════════════
def _as_number(v):
    """尽量转数字；转不了返回 None。"""
    if isinstance(v, bool):
        return 1 if v else 0
    if isinstance(v, (int, float)):
        return v
    try:
        s = str(v).strip()
        if not s:
            return None
        return float(s)
    except Exception:
        return None


#: ⭐ **中文商家输入 → 布尔归一表**
#:   商家不会打 "true" → 会打「是」「有」「VIP」「对」等
#:   ⛔ 但「非」「不是」「无」要先剥掉否定前缀
_BOOL_TRUE_WORDS = ("true", "是", "yes", "y", "1", "对", "有", "vip",
                    "会员", "是vip", "是会员")
_BOOL_FALSE_WORDS = ("false", "否", "no", "n", "0", "错", "无", "不是",
                     "不是vip", "非会员")
_BOOL_NEG_PREFIX = ("不", "非", "无", "没", "未")


def _as_bool(v):
    """
    把值归一为布尔。

    ⭐ **中文商家输入归一**（商家不会打 true）：
      是 / 有 / 对 / VIP / 会员 → True
      否 / 无 / 错 / 非会员      → False
      ⛔ 先剥否定前缀：「不是」→ 否 → False
    不是布尔 → None
    """
    if isinstance(v, bool):
        return v
    s = str(v).strip().lower()
    if not s:
        return None
    if s in _BOOL_TRUE_WORDS:
        return True
    if s in _BOOL_FALSE_WORDS:
        return False
    # ⭐ 否定前缀：「不是VIP」→ 剥「不」→ 「是vip」→ True → 取反 → False
    for pre in _BOOL_NEG_PREFIX:
        if s.startswith(pre) and len(s) > len(pre):
            _rest = s[len(pre):].strip()
            if _rest in _BOOL_TRUE_WORDS or _rest in _BOOL_FALSE_WORDS:
                _b = _as_bool(_rest)
                return (not _b) if _b is not None else None
    return None


def _compare(left, op: str, right) -> bool:
    """⭐ **单次比较**（支持数值 / 字符串 / 布尔）"""
    if op == "=" or op == "==":
        # ⭐ 布尔字面量归一（true/false/是/否 ↔ True/False）
        _lb = _as_bool(left)
        _rb = _as_bool(right)
        if _lb is not None and _rb is not None:
            return _lb == _rb
        # ⛔ 数字与数字字符串要相等（"29" == 29）
        ln, rn = _as_number(left), _as_number(right)
        if ln is not None and rn is not None:
            return abs(ln - rn) < 1e-9
        return str(left).strip() == str(right).strip()
    if op == "!=":
        return not _compare(left, "==", right)
    ln, rn = _as_number(left), _as_number(right)
    if ln is not None and rn is not None:
        if op == ">":
            return ln > rn
        if op == "<":
            return ln < rn
        if op == ">=":
            return ln >= rn
        if op == "<=":
            return ln <= rn
        return False
    # 字符串比较
    ls, rs = str(left), str(right)
    if op == ">":
        return ls > rs
    if op == "<":
        return ls < rs
    if op == ">=":
        return ls >= rs
    if op == "<=":
        return ls <= rs
    return False


def _eval_atom(expr: str, inputs: dict, outputs: dict,
               missing: list[str]) -> tuple[bool, bool]:
    """
    ⭐ **求值一个「比较原子」**

    返回 `(结果, 是否发生缺失/解析异常)`
    """
    s = str(expr or "").strip()
    if not s:
        return False, True

    # ── 布尔字面量 ──
    low = s.lower()
    if low in ("true", "1", "是", "yes"):
        return True, False
    if low in ("false", "0", "否", "no"):
        return False, False

    # ── NOT 前缀 ──
    for neg in _LOGICAL_NOT:
        if low.startswith(neg + " ") or low.startswith(neg + "(") or \
                (neg == "!" and s.startswith("!")):
            _rest = s[len(neg):].strip()
            if not _rest:
                return False, True
            ok, bad = _eval_atom(_rest, inputs, outputs, missing)
            if bad:
                return False, True
            return (not ok), False

    # ── 拆比较运算符 ──
    for tok, op in _COMPARATORS:
        idx = s.find(tok)
        if idx < 0:
            continue
        left_s = s[:idx].strip()
        right_s = s[idx + len(tok):].strip()
        # ⛔ **右值为空 → 表达式不完整**（`{{x}} == `）
        #   ⛔ 必须在「left/right 为空就 continue」**之前**判断
        #      否则会跳过这个运算符 → 整条当布尔变量 → reason 变成 ok
        if not right_s:
            return False, True
        if not left_s:
            continue
        # ⛔ 左值必须是真实变量（不允许字面量）
        lv, lfound = _resolve_expr_value(
            left_s, inputs, outputs, missing, allow_literal=False)
        # ✅ 右值允许裸词字面量（如「口红」「true」）
        rv, rfound = _resolve_expr_value(
            right_s, inputs, outputs, missing, allow_literal=True)
        if not lfound or not rfound:
            return False, True
        try:
            return _compare(lv, op, rv), False
        except Exception:
            return False, True

    # ── 无运算符 → 当作布尔变量 ──
    v, found = _resolve_expr_value(s, inputs, outputs, missing)
    if not found:
        return False, True
    if isinstance(v, bool):
        return v, False
    ln = _as_number(v)
    if ln is not None:
        return (ln != 0), False
    sv = str(v).strip().lower()
    if sv in ("true", "是", "yes", "1"):
        return True, False
    if sv in ("false", "否", "no", "0", ""):
        return False, False
    return bool(sv), False


def _resolve_expr_value(token: str, inputs: dict, outputs: dict,
                        missing: list[str], allow_literal: bool = False):
    """
    ⭐ **把表达式片段解析成一个值**

    · `{{key}}` / `{{#node.var#}}` → 模板引用
    · 裸 `key` / `node.var` → 变量引用
    · 引号字面量 → 原样返回
    """
    s = str(token or "").strip()
    if not s:
        return None, False
    # 去掉模板大括号
    _was_template = False
    if s.startswith("{{") and s.endswith("}}"):
        _was_template = True
        s = s[2:-2].strip()
        if s.startswith("#"):
            s = s[1:].strip()
        if s.endswith("#"):
            s = s[:-1].strip()
    # 去掉引号
    if len(s) >= 2 and s[0] == s[-1] and s[0] in ("'", '"'):
        return s[1:-1], True
    # 纯数字
    n = _as_number(s)
    if n is not None and str(n).split(".")[0] == s.split(".")[0] and \
            re.fullmatch(r"-?\d+(\.\d+)?", s):
        return n, True
    # 变量引用
    _was_template = False
    name = sub = ""
    if "." in s:
        name, sub = s.split(".", 1)
        name, sub = name.strip(), sub.strip()
    else:
        name = s
    found, val = resolve_variable(name, sub, inputs, outputs)
    if found:
        return val, True
    # ⭐ **裸词查不到变量 → 当字面量**
    #   ⛔ 只有「模板引用」`{{...}}` 找不到 → 变量缺失
    #   ⛔ 独立位置（allow_literal=False）→ 变量缺失（防「乱词当 True」）
    if _was_template or not allow_literal:
        missing.append(s)
        return None, False
    return s, True


def evaluate_expression(expr: str, inputs: dict, outputs: dict,
                         snapshots: dict | None = None) -> tuple[bool, str, str]:
    """
    ⭐ **求值一条条件表达式**

    返回 `(结果, 失败原因, 失败详情)`

    ⛔ **绝不抛异常** —— 任何异常都被吞掉并转成兜底信号
    """
    missing: list[str] = []
    snapshots = snapshots if snapshots is not None else {}
    try:
        s = str(expr or "").strip()
        if not s:
            return False, REASON_PARSE_ERROR, "条件表达式为空"

        # ── 拆分 AND / OR（顶层，不进括号）──
        or_parts = _split_top(s, _LOGICAL_OR, "or")
        if len(or_parts) > 1:
            for part in or_parts:
                ok, reason, detail = _eval_and(
                    part, inputs, outputs, missing, snapshots)
                if reason not in (REASON_OK, ""):
                    return False, reason, detail
                if ok:
                    return True, REASON_OK, ""
            return False, REASON_OK, ""

        return _eval_and(s, inputs, outputs, missing, snapshots)
    except Exception as e:                      # ⛔ 兜底：绝不崩链
        return False, REASON_SYNTAX_ERROR, f"{type(e).__name__}: {e}"[:200]


def _split_top(s: str, ops: tuple, kind: str) -> list[str]:
    """
    按顶层逻辑词切分（括号内不切）。

    2026-11-26 实测踩坑：模板大括号里的花括号会被当成"分组括号"，
    深度计数错位导致顶层 AND 拆不开，表达式整条被判为"变量缺失"。
    修法：先把模板大括号替换成占位符，切完再还原。

    注意：op 匹配必须用掩码版（_masked），否则索引错位。
    """
    # (1) 模板大括号 -> 占位符（纯 ASCII，无括号字符、无控制字符）
    _parts_tpl: list[str] = []
    for _m in re.finditer(r"\{\{.*?\}\}", str(s)):
        _parts_tpl.append(_m.group(0))
    _masked = re.sub(
        r"\{\{.*?\}\}",
        lambda m: "@@TPL" + str(_parts_tpl.index(m.group(0))) + "@@",
        str(s))

    parts: list[str] = []
    depth = 0
    buf: list[str] = []
    i = 0
    n = len(_masked)
    while i < n:
        ch = _masked[i]
        if ch in "([":
            depth += 1
            buf.append(ch)
            i += 1
            continue
        if ch in ")]":
            depth -= 1
            buf.append(ch)
            i += 1
            continue
        if depth == 0:
            hit = None
            for op in ops:
                # 关键：用掩码版做匹配（否则索引错位）
                if _masked.startswith(op, i):
                    # 英文词边界检查（避免 "orange" 被当成 "or"）
                    if op.isalpha():
                        before = _masked[i - 1] if i > 0 else " "
                        after_i = i + len(op)
                        after = _masked[after_i] if after_i < n else " "
                        if before.isalnum() or after.isalnum():
                            continue
                    hit = op
                    break
            if hit:
                parts.append("".join(buf).strip())
                buf = []
                i += len(hit)
                continue
        buf.append(ch)
        i += 1
    parts.append("".join(buf).strip())
    parts = [p for p in parts if p != ""]
    # (2) 还原模板占位符
    out: list[str] = []
    for _p in parts:
        _o = _p
        for _idx, _tpl in enumerate(_parts_tpl):
            _o = _o.replace("@@TPL" + str(_idx) + "@@", _tpl)
        out.append(_o)
    return out


def _eval_and(s: str, inputs: dict, outputs: dict, missing: list[str],
              snapshots: dict) -> tuple[bool, str, str]:
    """
    ⭐ **求值 AND 链**

    返回 `(结果, 失败原因, 失败详情)`
    """
    parts = _split_top(s, _LOGICAL_AND, "and")
    if len(parts) > 1:
        for part in parts:
            # 关键：用 _eval_and（会处理括号包裹），不用 _eval_atom
            ok, reason, detail = _eval_and(
                part, inputs, outputs, missing, snapshots)
            if reason not in (REASON_OK, ""):
                return False, reason, detail
            if not ok:
                return False, REASON_OK, ""
        return True, REASON_OK, ""
    # 括号包裹
    t = s.strip()
    if t.startswith("(") and t.endswith(")"):
        inner = t[1:-1].strip()
        # 括号内可能还有 OR
        or_parts = _split_top(inner, _LOGICAL_OR, "or")
        if len(or_parts) > 1:
            for part in or_parts:
                ok, reason, detail = _eval_and(
                    part, inputs, outputs, missing, snapshots)
                if reason not in (REASON_OK, ""):
                    return False, reason, detail
                if ok:
                    return True, REASON_OK, ""
            return False, REASON_OK, ""
        return _eval_and(inner, inputs, outputs, missing, snapshots)
    ok, bad = _eval_atom(t, inputs, outputs, missing)
    if bad:
        if missing:
            return False, REASON_VAR_MISSING, "变量缺失：" + ",".join(missing)
        return False, REASON_PARSE_ERROR, f"无法解析：{t!r}"
    return ok, REASON_OK, ""


# ═════════════════════════════════════════════════════════════════════
#  分支节点求值（② 规则：互斥 + 默认兜底）
# ═════════════════════════════════════════════════════════════════════
def has_template_ref(expr: str) -> bool:
    """
    ⭐ **条件里是否含「平台变量引用」**（`{{...}}` / `{{#node.var#}}`）

    ⛔ **这是「存量兼容」的关键判据**（红线 ④.1 / ④.2）
      · 条件**含** `{{...}}` → 真实可求值 → **参与路由**
      · 条件**不含** `{{...}}` → 语义描述（如 `rating >= 4`）
        → 存量预制规格的占位条件 → **不参与路由**
        → 保持原行为（执行全部下游）→ 存量 77 个零影响
    """
    return bool(re.search(r"\{\{.*?\}\}", str(expr or "")))


def node_has_dynamic_condition(node: dict) -> bool:
    """
    ⭐ **该分支节点是否含「真实可求值条件」**

    → 至少一条分支的条件含 `{{...}}` 引用
    """
    branches = node.get("branches") or []
    if not isinstance(branches, list):
        return False
    for br in branches:
        if not isinstance(br, dict):
            continue
        if has_template_ref(br.get("condition") or ""):
            return True
    return False


def evaluate_branch_node(node: dict, edges: list[dict], inputs: dict,
                         outputs: dict,
                         node_types: dict | None = None) -> BranchDecision:
    """
    ⭐ **对单个分支节点做真实条件求值**

    流程：
      ① 逐条求值 branches[].condition（**记录原始表达式 + 变量快照**）
      ② 命中 → 选中该分支（**互斥：只取第一条**）
      ③ 全不命中 → **强制走默认兜底分支**
      ④ 计算**被跳过的节点清单**（未命中分支的所有下游）
    """
    t0 = time.time()
    dec = BranchDecision()
    dec.node_id = str(node.get("id") or "")
    dec.node_label = str(node.get("label") or dec.node_id)

    _node_type_map = dict(node_types or {})

    branches = node.get("branches") or []
    if not isinstance(branches, list) or not branches:
        dec.reason = REASON_NO_MATCH
        dec.reason_detail = "分支节点没有分支配置"
        dec.error_code = ERR_E029
        dec.elapsed_ms = int((time.time() - t0) * 1000)
        return dec

    # ── ① 逐条求值 ──
    for br in branches:
        if not isinstance(br, dict):
            continue
        cond = str(br.get("condition") or "")
        bid = str(br.get("id") or br.get("name") or "")
        bname = str(br.get("name") or "")
        dec.expressions.append({
            "branch_id": bid, "branch_name": bname,
            "condition": cond, "is_default": bool(br.get("is_default")),
        })
        if not cond.strip():
            # 空条件 → 视为默认分支（不参与真值判断）
            dec.results.append(False)
            continue
        ok, reason, detail = evaluate_expression(
            cond, inputs, outputs, dec.snapshots)
        dec.results.append(ok)
        if not ok and reason != REASON_OK:
            if dec.reason == REASON_OK:
                dec.reason = reason
                dec.reason_detail = detail
                dec.error_code = (ERR_E028 if reason == REASON_VAR_MISSING
                                  else ERR_E027)

    # ── 记录变量快照（强制日志第 2 项）──
    # ⭐ **只记模板引用**（裸词是字面量，不算变量）
    for (name, sub) in extract_variables(
            " || ".join([str(e.get("condition") or "")
                         for e in dec.expressions]), template_only=True):
        found, val = resolve_variable(name, sub, inputs, outputs)
        key = f"{name}.{sub}" if sub else name
        dec.snapshots[key] = val if found else None
        if not found:
            dec.missing_vars.append(key)

    # ── ② 命中（互斥：只取第一条）──
    idx = -1
    for i, (e, r) in enumerate(zip(dec.expressions, dec.results)):
        if r:
            idx = i
            break

    if idx >= 0:
        dec.selected_id = dec.expressions[idx]["branch_id"]
        dec.selected_name = dec.expressions[idx]["branch_name"]
        if dec.reason == REASON_OK:
            dec.reason = REASON_OK
    else:
        # ── ③ 无任何分支命中 → **强制走默认兜底分支** ──
        _default = None
        for i, e in enumerate(dec.expressions):
            if e.get("is_default"):
                _default = i
                break
        if _default is None:
            # 没有显式 default → 找 name 含「默认/default」或空条件的
            for i, e in enumerate(dec.expressions):
                _bn = str(e.get("branch_name") or "").lower()
                if "默认" in _bn or "default" in _bn or \
                        not str(e.get("condition") or "").strip():
                    _default = i
                    break
        if _default is not None:
            idx = _default
            dec.selected_id = dec.expressions[idx]["branch_id"]
            dec.selected_name = dec.expressions[idx]["branch_name"]
            if dec.reason == REASON_OK:
                dec.reason = REASON_NO_MATCH
                dec.reason_detail = "无分支命中 → 走默认兜底分支"
        else:
            # ⛔ 连默认都没有 → 记错误码，降级为「不选分支」（不中断）
            dec.reason = REASON_NO_MATCH
            dec.reason_detail = "无分支命中且无默认兜底分支"
            dec.error_code = ERR_E029

    # ── ④ 计算被跳过的节点清单 ──
    dec.skipped_nodes = compute_skipped_nodes(
        dec.node_id, idx, branches, edges, dec.selected_id,
        node_types=_node_type_map)

    dec.elapsed_ms = int((time.time() - t0) * 1000)
    return dec


def compute_skipped_nodes(branch_id: str, selected_idx: int,
                           branches: list, edges: list[dict],
                           selected_branch_id: str,
                           node_types: dict | None = None) -> list[str]:
    """
    ⭐ **计算「被跳过的节点 ID 清单」**

    规则：
      · 找出从该分支节点出发的所有边
      · 属于**选中分支**的边 → 其下游（递归）**保留**
      · 属于**其它分支**的边 → 其下游（递归）**全部跳过**
      · 选中分支的边靠**出口标识**区分：
          - Dify if-else：`source_handle` ∈ {'true','false'}
          - Dify question-classifier：`source_handle` = 分支 case_id
          - Flowise seqCondition：无 handle → **按声明顺序**对应 branches[]
    """
    by_id = {str(n.get("id") or "") for n in []}
    out_edges = [e for e in (edges or [])
                 if isinstance(e, dict) and str(e.get("from") or "") == branch_id]
    if not out_edges:
        return []

    # ── 建立「出口 → 分支」映射 ──
    # ⭐⭐⭐ **2026-11-26 实测踩坑**：不能靠分支 name 猜 handle
    #   Dify if-else 的分支 name 是「是VIP」「非VIP」→ 猜不到 "true"/"false"
    #   → 全部出边都落到「未命中」→ 命中分支的下游也被跳过（整条链断掉）
    # → 修法：**先按 source_handle 把出边分组**，再与分支**按声明顺序对齐**
    #   （社区模板的分支声明顺序 == 出口顺序）
    _out_handles: list[str] = []
    for _e in out_edges:
        _h = str(_e.get("source_handle") or "")
        if _h not in _out_handles:
            _out_handles.append(_h)

    handle_to_branch: dict[str, str] = {}
    _valid_branches = [b for b in branches if isinstance(b, dict)]

    # ① 显式 handle（分支自带 handle 字段）→ 最高优先级
    for br in _valid_branches:
        bid = str(br.get("id") or br.get("name") or "")
        h = br.get("handle") or br.get("source_handle")
        if h:
            handle_to_branch[str(h)] = bid
        if br.get("case_id"):
            handle_to_branch.setdefault(str(br["case_id"]), bid)

    # ② 分支名与 handle 名直接匹配（true/false/case_id）
    for br in _valid_branches:
        bid = str(br.get("id") or br.get("name") or "")
        _n = str(br.get("name") or "").strip().lower()
        for _h in _out_handles:
            _hl = _h.strip().lower()
            if _n and (_n == _hl or
                       (_n in ("true", "是", "分支1", "true_branch")
                        and _hl == "true") or
                       (_n in ("false", "否", "分支2", "false_branch")
                        and _hl == "false")):
                handle_to_branch.setdefault(_h, bid)

    # ③ ⭐ **按声明顺序对齐**（出口顺序 == 分支顺序）
    #   ⚠️ 出边数可能 **少于** 分支数（默认分支通常没有出边）
    #   → 只要「出边数 <= 分支数」就按顺序对齐前 N 个分支
    _ordered_handles = [h for h in _out_handles if h not in handle_to_branch]
    if _ordered_handles and len(_out_handles) <= len(_valid_branches):
        for _i, _h in enumerate(_ordered_handles):
            handle_to_branch.setdefault(
                _h, str(_valid_branches[_i].get("id") or
                        _valid_branches[_i].get("name") or ""))
    # ④ 兜底：出口数 == 分支数 → 仍按顺序对齐（即使已有部分映射）
    if not handle_to_branch and len(_valid_branches) == len(_out_handles):
        for _i, _h in enumerate(_out_handles):
            handle_to_branch.setdefault(
                _h, str(_valid_branches[_i].get("id") or
                        _valid_branches[_i].get("name") or ""))
    # ⑤ 最后兜底：给剩余分支挂顺序键
    for i, br in enumerate(_valid_branches):
        bid = str(br.get("id") or br.get("name") or "")
        handle_to_branch.setdefault(f"__ord_{i}", bid)

    selected_handle = None
    # ① 优先反查**真实 handle**（不是顺序键）
    for h, bid in handle_to_branch.items():
        if bid == selected_branch_id and not h.startswith("__ord_"):
            selected_handle = h
            break
    # ② 找不到 → 用顺序键
    if selected_handle is None:
        for i, br in enumerate(branches):
            if not isinstance(br, dict):
                continue
            if str(br.get("id") or br.get("name") or "") == selected_branch_id:
                selected_handle = f"__ord_{i}"
                break

    # ── 分组：选中分支的下游 vs 其它分支的下游 ──
    kept_roots: list[str] = []
    skipped_roots: list[str] = []
    for e in out_edges:
        handle = str(e.get("source_handle") or "")
        to = str(e.get("to") or "")
        if not to:
            continue
        # 该出口归属哪个分支
        owner = handle_to_branch.get(handle, "")
        if owner and owner == selected_branch_id:
            kept_roots.append(to)
        elif not owner and selected_handle and \
                selected_handle.startswith("__ord_"):
            # 无映射 → 用顺序兜底
            if handle_to_branch.get(selected_handle) == selected_branch_id:
                kept_roots.append(to)
            else:
                skipped_roots.append(to)
        else:
            skipped_roots.append(to)

    # ⭐ 递归收集被跳过的整条下游
    skipped: set[str] = set()
    adj: dict[str, list[str]] = {}
    for e in (edges or []):
        if not isinstance(e, dict):
            continue
        a, b = str(e.get("from") or ""), str(e.get("to") or "")
        if a and b:
            adj.setdefault(a, []).append(b)
    stack = list(skipped_roots)
    while stack:
        cur = stack.pop()
        if cur in skipped:
            continue
        skipped.add(cur)
        stack.extend(adj.get(cur) or [])

    # ⛔ 被跳过的节点里，**不能包含**选中分支的下游（两条分支可能汇聚）
    kept: set[str] = set()
    stack = list(kept_roots)
    while stack:
        cur = stack.pop()
        if cur in kept:
            continue
        kept.add(cur)
        stack.extend(adj.get(cur) or [])
    skipped -= kept
    # ⭐ **audit / assemble 不算「跳过」**（它们永远执行 → 不该出现在清单里）
    if node_types:
        skipped = {s for s in skipped
                   if str(node_types.get(s) or "") not in ("audit", "assemble")}
    return sorted(skipped)


# ═════════════════════════════════════════════════════════════════════
#  守卫用：分支表达式合法性 / 变量完整性 / 幂等
# ═════════════════════════════════════════════════════════════════════
def check_branch_expressions(node: dict) -> list[dict]:
    """
    ⭐ **分支表达式合法性校验**（守卫用）

    返回问题列表（空 = 合法）
    """
    issues: list[dict] = []
    nid = str(node.get("id") or "")
    branches = node.get("branches") or []
    if not isinstance(branches, list) or not branches:
        return [{"code": ERR_E029, "node": nid,
                 "msg": f"分支节点 {nid} 缺少 branches 配置"}]
    has_default = False
    for i, br in enumerate(branches):
        if not isinstance(br, dict):
            issues.append({"code": ERR_E027, "node": nid,
                           "msg": f"分支节点 {nid} 第 {i + 1} 条分支不是对象"})
            continue
        cond = str(br.get("condition") or "")
        bname = str(br.get("name") or "")
        if br.get("is_default"):
            has_default = True
        if not cond.strip():
            # 空条件 → 视为默认分支
            if not br.get("is_default"):
                issues.append({
                    "code": ERR_E027, "node": nid,
                    "msg": f"分支节点 {nid} 分支「{bname or i + 1}」"
                           f"条件为空且未标记 is_default"})
            continue
        # ⭐ 语法合法性：括号配平 + 运算符合法
        _bal = cond.count("(") - cond.count(")")
        if _bal != 0:
            issues.append({
                "code": ERR_E027, "node": nid,
                "msg": f"分支节点 {nid} 分支「{bname or i + 1}」"
                       f"条件括号不配平：{cond!r}"})
            continue
        try:
            ok, reason, detail = evaluate_expression(cond, {}, {})
            # 用空变量求值 → 必然「变量缺失」→ 但**不应**是语法错误
            if reason == REASON_SYNTAX_ERROR:
                issues.append({
                    "code": ERR_E027, "node": nid,
                    "msg": f"分支节点 {nid} 分支「{bname or i + 1}」"
                           f"表达式语法非法：{detail}"})
        except Exception as e:
            issues.append({
                "code": ERR_E027, "node": nid,
                "msg": f"分支节点 {nid} 分支「{bname or i + 1}」"
                       f"表达式求值异常：{e}"})
    if not has_default:
        # 没有显式默认 → 允许（运行时按 name 兜底），但给个 warning 级提示
        issues.append({
            "code": ERR_E029, "node": nid, "level": "warning",
            "msg": f"分支节点 {nid} 未标记默认兜底分支（is_default）"})
    return issues


def check_branch_variables(node: dict, edges: list[dict],
                           known_slots: list[str] | None = None
                           ) -> list[dict]:
    """
    ⭐ **分支变量完整性校验**（守卫用）

    · 分支条件里引用的变量，必须能在「顶层入参」或「上游节点输出」里找到
    · ⛔ 找不到 → E028

    `known_slots` 为 None → 只做**语法层**检查（不检查变量是否存在，
    因为上游节点输出要运行时才知道）。
    """
    issues: list[dict] = []
    nid = str(node.get("id") or "")
    branches = node.get("branches") or []
    if not isinstance(branches, list):
        return issues
    for br in branches:
        if not isinstance(br, dict):
            continue
        cond = str(br.get("condition") or "")
        if not cond.strip():
            continue
        # ⛔ **只查模板引用**（`{{...}}`）
        #   裸词（如 `== A` 的 A）是**字面量**，不是变量 → 不能报「未定义」
        for (name, sub) in extract_variables(cond, template_only=True):
            if known_slots is None:
                continue
            key = f"{name}.{sub}" if sub else name
            if key in (known_slots or []):
                continue
            if name in (known_slots or []):
                continue
            issues.append({
                "code": ERR_E028, "node": nid,
                "msg": f"分支节点 {nid} 条件引用了未定义变量 {key}"})
    return issues


def check_branch_idempotent(node: dict) -> list[dict]:
    """
    ⭐ **分支路由幂等校验**（守卫用）

    · 同一分支节点**不得有重复的分支 ID / 名称**
    · 同一分支节点**不得有重复的出口连线**（同一 target 走两个分支 → 路由歧义）
    """
    issues: list[dict] = []
    nid = str(node.get("id") or "")
    branches = node.get("branches") or []
    if not isinstance(branches, list):
        return issues
    seen_id: set[str] = set()
    seen_name: set[str] = set()
    for br in branches:
        if not isinstance(br, dict):
            continue
        bid = str(br.get("id") or "")
        bname = str(br.get("name") or "")
        if bid and bid in seen_id:
            issues.append({"code": ERR_E027, "node": nid,
                           "msg": f"分支节点 {nid} 分支 ID 重复：{bid}"})
        if bid:
            seen_id.add(bid)
        if bname and bname in seen_name:
            issues.append({"code": ERR_E027, "node": nid,
                           "msg": f"分支节点 {nid} 分支名称重复：{bname}"})
        if bname:
            seen_name.add(bname)
    return issues
