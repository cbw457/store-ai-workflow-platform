# -*- coding: utf-8 -*-
"""
中转站模型网关（LLM Gateway）
=================================

⭐ 这是「垂直商家封闭式 AI 智能体平台」的**模型层**，也是整套商业模式的技术轴心
------------------------------------------------------------------------
用户的运营模式（2026-11-23/24 明确）：
  · 前期所有入驻商家**共用平台方的一套 MiniMax 套餐**（中转站模式）
  · 累计付费用户到 10 人 → 支持**私有化独立部署**：客户自己买模型、平台方配接口
  · 框架永久复用：前期共享、后期拆分，一人一套

→ 所以「用谁的模型」必须是一个**运行时可切换的策略**，而不是写死在代码里。

⛔⛔⛔ **三条铁律**
------------------------------------------------------------------------
① **没有可用模型 → 绝不静默降级成"编一个答案"**
   平台的立身之本是「不瞎编」。模型通道挂了 → 明确报「服务暂不可用」
   → 绝不退化成模板套话或空产出（那等于骗商家）

② **模型只能做「分类 / 追问 / 解释」，不能做「事实生成」**
   事实内容（价格、库存、毛利、文案数字）**一律来自能力包和知识库**
   → LLM 在这里的角色是**路由器 + 翻译官**，不是内容生产者
   → 这是「零自创原则」在代码里的落点

③ **每次调用都记账**（token / 耗时 / 成败 / 租户）
   → 平台方才知道共享套餐的成本曲线，才能决定什么时候该推私有化
   → 私有化阈值（10 人）这个决策必须**有数据支撑**，不能拍脑袋
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# ⛔ 环境文件（平台方自己的 MiniMax key 放这里；商家端永远读不到）
ENV_FILE = Path(os.environ.get(
    "HERMES_ENV", r"C:\Users\cbw\AppData\Local\hermes\.env"))


# ═════════════════════════════════════════════════════════════════════
#  模型配置（每个租户一套）
# ═════════════════════════════════════════════════════════════════════
@dataclass
class ModelConfig:
    """
    一个租户的模型配置。

    ⛔ **两种模式**
      · shared  —— 用平台方的公共模型（平台方垫 token 成本）
      · private —— 用商家自己的模型（商家自己买，平台方只配接口）

    ⚠️ 商家端的界面**不允许**改 shared 模式下的这些字段
       （否则商家能改 base_url/key 去偷平台方的额度）
       → 这条由 server.py 的接口层强制（见 server.py 的 _save_model_cfg）
    """
    tenant: str = "default"
    mode: str = "shared"              # shared / private
    base_url: str = ""                # 空 = 用平台默认
    api_key: str = ""                 # 空 = 用平台默认（shared）
    model: str = ""                   # 空 = 用平台默认
    provider: str = ""                # openai_compatible / anthropic / none
    temperature: float = 0.2
    max_tokens: int = 8192
    timeout: int = 180
    enabled: bool = True              # 关掉 = 纯模板模式，不调模型
    updated_at: float = 0.0

    def to_public(self) -> dict:
        """对外快照：**绝不含 key 明文**。"""
        return {
            "tenant": self.tenant,
            "mode": self.mode,
            "provider": self.provider or ("platform" if self.mode == "shared"
                                          else "custom"),
            "model": self.model or "(平台默认)",
            "base_url": _mask_url(self.base_url) if self.base_url else "(平台默认)",
            "has_key": bool(self.api_key),
            "temperature": self.temperature,
            "max_tokens": self.max_tokens,
            "timeout": self.timeout,
            "enabled": self.enabled,
            "updated_at": self.updated_at,
        }


def _mask_url(u: str) -> str:
    """URL 脱敏（去掉可能带 key 的 query）"""
    if not u:
        return ""
    return u.split("?")[0]


class ModelConfigStore:
    """模型配置存储（SQLite，和平台其他数据同目录）。"""

    def __init__(self, db_path: Path | None = None):
        self.db_path = Path(db_path) if db_path else \
            ROOT / "07_知识库" / "model_config.sqlite"
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._con = None
        self._init()

    def _c(self):
        if self._con is None:
            import sqlite3
            self._con = sqlite3.connect(str(self.db_path),
                                        check_same_thread=False)
            self._con.row_factory = sqlite3.Row
        return self._con

    def _init(self):
        c = self._c()
        c.execute("""
            CREATE TABLE IF NOT EXISTS model_config (
                tenant      TEXT PRIMARY KEY,
                mode        TEXT NOT NULL DEFAULT 'shared',
                base_url    TEXT DEFAULT '',
                api_key     TEXT DEFAULT '',
                model       TEXT DEFAULT '',
                provider    TEXT DEFAULT '',
                temperature REAL DEFAULT 0.2,
                max_tokens  INTEGER DEFAULT 8192,
                timeout     INTEGER DEFAULT 180,
                enabled     INTEGER DEFAULT 1,
                updated_at  REAL DEFAULT 0
            )""")
        c.execute("""
            CREATE TABLE IF NOT EXISTS model_calls (
                id        INTEGER PRIMARY KEY AUTOINCREMENT,
                ts        REAL NOT NULL,
                tenant    TEXT NOT NULL,
                purpose   TEXT NOT NULL,
                model     TEXT DEFAULT '',
                mode      TEXT DEFAULT 'shared',
                ok        INTEGER DEFAULT 1,
                duration  REAL DEFAULT 0,
                prompt_tokens  INTEGER DEFAULT 0,
                completion_tokens INTEGER DEFAULT 0,
                error     TEXT DEFAULT ''
            )""")
        c.execute("CREATE INDEX IF NOT EXISTS idx_mc_ts "
                  "ON model_calls(ts DESC)")
        c.execute("CREATE INDEX IF NOT EXISTS idx_mc_tenant "
                  "ON model_calls(tenant, ts DESC)")
        c.commit()

    def get(self, tenant: str = "default") -> ModelConfig:
        row = self._c().execute(
            "SELECT * FROM model_config WHERE tenant=?", (tenant,)).fetchone()
        if not row:
            return ModelConfig(tenant=tenant)
        return ModelConfig(
            tenant=row["tenant"], mode=row["mode"] or "shared",
            base_url=row["base_url"] or "", api_key=row["api_key"] or "",
            model=row["model"] or "", provider=row["provider"] or "",
            temperature=float(row["temperature"] or 0.2),
            max_tokens=int(row["max_tokens"] or 8192),
            timeout=int(row["timeout"] or 180),
            enabled=bool(row["enabled"]),
            updated_at=float(row["updated_at"] or 0))

    def save(self, cfg: ModelConfig) -> ModelConfig:
        cfg.updated_at = time.time()
        with self._lock:
            self._c().execute(
                "INSERT INTO model_config "
                "(tenant,mode,base_url,api_key,model,provider,temperature,"
                " max_tokens,timeout,enabled,updated_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(tenant) DO UPDATE SET "
                "mode=excluded.mode, base_url=excluded.base_url, "
                "api_key=excluded.api_key, model=excluded.model, "
                "provider=excluded.provider, temperature=excluded.temperature, "
                "max_tokens=excluded.max_tokens, timeout=excluded.timeout, "
                "enabled=excluded.enabled, updated_at=excluded.updated_at",
                (cfg.tenant, cfg.mode, cfg.base_url, cfg.api_key, cfg.model,
                 cfg.provider, cfg.temperature, cfg.max_tokens, cfg.timeout,
                 1 if cfg.enabled else 0, cfg.updated_at))
            self._c().commit()
        return cfg

    def close(self):
        """关掉 SQLite 连接（⛔ Windows 上不关 → 临时文件删不掉）。"""
        try:
            if self._con is not None:
                self._con.close()
                self._con = None
        except Exception:
            pass

    def list_all(self) -> list[dict]:
        rows = self._c().execute(
            "SELECT * FROM model_config ORDER BY tenant").fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d.pop("api_key", None)
            d["has_key"] = bool(r["api_key"])
            out.append(d)
        return out

    def delete(self, tenant: str) -> bool:
        with self._lock:
            cur = self._c().execute(
                "DELETE FROM model_config WHERE tenant=?", (tenant,))
            self._c().commit()
            return cur.rowcount > 0

    # ── 记账 ──
    def record_call(self, tenant: str, purpose: str, model: str, mode: str,
                    ok: bool, duration: float, prompt_tokens: int = 0,
                    completion_tokens: int = 0, error: str = ""):
        try:
            with self._lock:
                self._c().execute(
                    "INSERT INTO model_calls (ts,tenant,purpose,model,mode,ok,"
                    "duration,prompt_tokens,completion_tokens,error) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?)",
                    (time.time(), tenant, purpose, model, mode,
                     1 if ok else 0, float(duration or 0),
                     int(prompt_tokens or 0), int(completion_tokens or 0),
                     str(error or "")[:400]))
                self._c().commit()
        except Exception:
            pass

    def usage_stats(self, tenant: str = "", days: int = 30) -> dict:
        since = time.time() - days * 86400
        q = "SELECT * FROM model_calls WHERE ts>=?"
        args: list = [since]
        if tenant:
            q += " AND tenant=?"
            args.append(tenant)
        rows = self._c().execute(q, args).fetchall()
        ok_n = sum(1 for r in rows if r["ok"])
        pt = sum(int(r["prompt_tokens"] or 0) for r in rows)
        ct = sum(int(r["completion_tokens"] or 0) for r in rows)
        dur = sum(float(r["duration"] or 0) for r in rows)
        by_purpose: dict[str, int] = {}
        for r in rows:
            p = r["purpose"] or "?"
            by_purpose[p] = by_purpose.get(p, 0) + 1
        return {
            "calls": len(rows),
            "ok": ok_n,
            "failed": len(rows) - ok_n,
            "success_rate": round(ok_n / len(rows), 3) if rows else 0.0,
            "prompt_tokens": pt,
            "completion_tokens": ct,
            "total_tokens": pt + ct,
            "total_duration_s": round(dur, 1),
            "avg_duration_s": round(dur / len(rows), 2) if rows else 0.0,
            "by_purpose": by_purpose,
            "window_days": days,
        }


# ═════════════════════════════════════════════════════════════════════
#  平台默认配置（shared 模式）
# ═════════════════════════════════════════════════════════════════════
def _load_env() -> dict:
    cfg: dict[str, str] = {}
    try:
        if ENV_FILE.exists():
            for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                cfg[k.strip()] = v.strip().strip('"').strip("'")
    except Exception:
        pass
    return cfg


_PLATFORM_ENV = _load_env()

#: 平台方公共模型（商家端看不到 key，只看到"平台默认"）
PLATFORM_DEFAULT = {
    "base_url": _PLATFORM_ENV.get("MINIMAX_CN_API_BASE",
                                 "https://api.minimaxi.com/v1"),
    "api_key": _PLATFORM_ENV.get("MINIMAX_CN_API_KEY", ""),
    "model": _PLATFORM_ENV.get("MINIMAX_CN_MODEL", "MiniMax-M3.1-Flash"),
}

#: 平台方自己的对外中转地址（正式商用时把商家流量导到这里）
#: ⚠️ 现在还没有对外服务 → 先留空。填上后：
#:    ① 商家端的 shared 模式调用的是**平台方的中转接口**
#:    ② 平台方在中间统一记账 / 限流 / 审计
#:    ③ 私有化后单个商家改用自己的接口，不影响其他商家
PLATFORM_RELAY_BASE = os.environ.get("SAAP_RELAY_BASE", "")


# ═════════════════════════════════════════════════════════════════════
#  网关
# ═════════════════════════════════════════════════════════════════════
class LLMError(Exception):
    """模型调用失败（**永远要带可执行的修复建议**）。"""

    def __init__(self, reason: str, fix: str = "", retryable: bool = False):
        super().__init__(reason)
        self.reason = reason
        self.fix = fix
        self.retryable = retryable


class LLMGateway:
    """
    模型网关。

    ⛔ **唯一对外入口**。任何要调模型的地方都走这里 → 才能统一记账 / 限流 / 审计。
    """

    def __init__(self, store: ModelConfigStore | None = None,
                 entitlement=None):
        self.store = store or ModelConfigStore()
        # ⛔ 冻结检查用（可选注入，避免循环依赖）
        self._entitlement = entitlement
        self._lock = threading.RLock()

    # ── 配置解析 ──
    def resolve(self, tenant: str = "default") -> dict:
        """
        解析某租户实际该用的模型配置。

        ⛔ shared 模式下**必须回落到平台默认**：
           商家把 shared 的 key 清空 → 不能变成「无模型」，
           因为平台方已经承诺了共享套餐。

        ⛔⛔⛔ **冻结的租户直接拒绝**（2026-11-24 验收要求）
           冻结 = 平台方切断服务 → 模型调用必须硬失败
           → 绝不能"冻结了但还能偷偷调模型烧额度"
        """
        # ⛔ 冻结检查放在最前面（任何解析之前）
        if self._entitlement is not None and \
                self._entitlement.is_frozen(tenant):
            raise LLMError(
                f"账号已冻结（租户 {tenant}）",
                fix=f"冻结原因：{self._entitlement.store.get(tenant).freeze_reason}"
                    f"；联系平台方解冻")

        cfg = self.store.get(tenant)
        out = {
            "tenant": tenant,
            "mode": cfg.mode if cfg.mode in ("shared", "private") else "shared",
            "enabled": cfg.enabled,
            "base_url": cfg.base_url.strip(),
            "api_key": cfg.api_key.strip(),
            "model": cfg.model.strip(),
            "provider": (cfg.provider or "openai_compatible").strip(),
            "temperature": cfg.temperature,
            "max_tokens": cfg.max_tokens,
            "timeout": cfg.timeout,
        }
        if out["mode"] == "shared":
            # ⛔ 共享模式：**平台方的中转地址优先**，其次才是直连
            out["base_url"] = (PLATFORM_RELAY_BASE
                               or out["base_url"]
                               or PLATFORM_DEFAULT["base_url"])
            out["api_key"] = (PLATFORM_DEFAULT["api_key"]
                              or out["api_key"])
            out["model"] = (out["model"]
                            or PLATFORM_DEFAULT["model"])
            out["provider"] = "platform"
        if not out["api_key"]:
            raise LLMError(
                f"没有可用的模型凭证（租户 {tenant}，模式 {out['mode']}）",
                fix="平台方：检查平台默认 key 是否配置；"
                    "商家：让其粘贴自己的模型接口信息后重试")
        if not out["base_url"]:
            raise LLMError("没有模型接口地址",
                           fix="平台方：检查模型 base_url 配置")
        return out

    # ── 主调用 ──
    def chat(self, tenant: str, system: str, user: str,
             purpose: str = "generic",
             json_mode: bool = False,
             max_tokens: int | None = None,
             temperature: float | None = None) -> dict:
        """
        调模型。

        返回 {"ok": True, "text": ..., "model": ..., "usage": {...}}
        失败抛 LLMError（**带 fix**）。
        """
        try:
            conf = self.resolve(tenant)
        except LLMError as e:
            self.store.record_call(tenant, purpose, "", "shared", False, 0,
                                   error=e.reason)
            raise

        if not conf["enabled"]:
            raise LLMError(
                "该租户已关闭模型调用（纯模板模式）",
                fix="在「更多 → 设置」里开启模型，或让平台方恢复")

        mt = int(max_tokens or conf["max_tokens"] or 8192)
        tp = float(temperature if temperature is not None
                   else conf["temperature"])

        body: dict = {
            "model": conf["model"],
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "temperature": tp,
            "max_tokens": mt,
        }
        if json_mode:
            body["response_format"] = {"type": "json_object"}

        url = conf["base_url"].rstrip("/") + "/chat/completions"
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers = {
            "Authorization": f"Bearer {conf['api_key']}",
            "Content-Type": "application/json",
        }

        started = time.time()
        last_err = ""
        # ⛔ 退避重试：MiniMax 过载会返 429/503/529
        for attempt in range(4):
            try:
                req = urllib.request.Request(url, data=data, headers=headers,
                                             method="POST")
                with urllib.request.urlopen(
                        req, timeout=conf["timeout"]) as r:
                    raw = r.read().decode("utf-8")
                d = json.loads(raw)
                out_txt = ((d.get("choices") or [{}])[0]
                           .get("message", {}) or {}).get("content", "") or ""
                if not out_txt.strip():
                    raise LLMError("模型返回空内容",
                                   fix="重试一次；持续为空则检查模型服务")
                usage = d.get("usage") or {}
                dur = time.time() - started
                self.store.record_call(
                    tenant, purpose, conf["model"], conf["mode"], True, dur,
                    int(usage.get("prompt_tokens") or 0),
                    int(usage.get("completion_tokens") or 0))
                return {"ok": True, "text": out_txt, "model": conf["model"],
                        "mode": conf["mode"], "duration": round(dur, 2),
                        "usage": {
                            "prompt_tokens": int(usage.get("prompt_tokens") or 0),
                            "completion_tokens": int(
                                usage.get("completion_tokens") or 0),
                        }}
            except urllib.error.HTTPError as e:
                last_err = f"HTTP {e.code}"
                retryable = e.code in (429, 500, 502, 503, 504, 529)
                if retryable and attempt < 3:
                    wait = min(2 ** (attempt + 1), 20)
                    time.sleep(wait)
                    continue
                self.store.record_call(tenant, purpose, conf["model"],
                                       conf["mode"], False,
                                       time.time() - started,
                                       error=last_err)
                raise LLMError(
                    f"模型服务返回 {e.code}",
                    fix=("服务过载，稍后重试" if retryable
                         else "检查模型接口地址和 key 是否正确"))
            except LLMError:
                raise
            except Exception as e:
                last_err = f"{type(e).__name__}: {e}"
                if attempt < 3:
                    time.sleep(min(2 ** (attempt + 1), 20))
                    continue
                self.store.record_call(tenant, purpose, conf["model"],
                                       conf["mode"], False,
                                       time.time() - started, error=last_err)
                raise LLMError(f"模型调用失败：{last_err}",
                               fix="检查网络与模型服务状态")

    # ── 结构化调用（分类 / 抽取）──
    def classify(self, tenant: str, system: str, user: str,
                 purpose: str = "classify",
                 max_tokens: int = 1024) -> dict | None:
        """
        结构化调用，失败返回 None（**调用方自己决定降级**）。

        ⛔ 返回 None 表示「模型不可用/输出不可解析」
           → 调用方**绝不能**把 None 当成「匹配到了某个服务」
           → 只能当成「无法判断」→ 走未开发兜底
        """
        try:
            r = self.chat(tenant, system, user, purpose=purpose,
                          json_mode=True, max_tokens=max_tokens)
        except LLMError:
            return None
        v = parse_json_loose(r["text"])
        if not isinstance(v, dict):
            return None
        return v

    # ── 状态 ──
    def status(self, tenant: str = "default") -> dict:
        try:
            conf = self.resolve(tenant)
            return {"ok": True, "mode": conf["mode"],
                    "model": conf["model"], "provider": conf["provider"],
                    "base_url": _mask_url(conf["base_url"]),
                    "relay": bool(PLATFORM_RELAY_BASE)}
        except LLMError as e:
            return {"ok": False, "mode": "none", "error": e.reason,
                    "fix": e.fix}

    def usage(self, tenant: str = "", days: int = 30) -> dict:
        return self.store.usage_stats(tenant=tenant, days=days)


# ═════════════════════════════════════════════════════════════════════
#  JSON 解析（容错）—— 实战踩过的坑全在这
# ═════════════════════════════════════════════════════════════════════
def parse_json_loose(text: str) -> dict | None:
    """
    容错解析模型返回的 JSON。

    ⛔ 为什么必须容错（实战踩过）：
       模型返回的 JSON 经常不是「纯 JSON」：
         · 前后带说明文字：「好的，我的判断是 {...}」
         · 单引号：{'ok': true}
         · 尾逗号：{"ok": true,}
       严格 json.loads 全会炸 → 分类失败 → 走未开发兜底 → 明明能答却答不了
    """
    t = (text or "").strip()
    if not t:
        return None
    try:
        return json.loads(t)
    except Exception:
        pass
    m = re.search(r"\{.*\}", t, re.S)
    if m:
        blob = m.group(0)
        try:
            return json.loads(blob)
        except Exception:
            pass
        blob2 = re.sub(r",\s*([}\]])", r"\1", blob)
        blob2 = re.sub(r"'([^']*)'", r'"\1"', blob2)
        try:
            return json.loads(blob2)
        except Exception:
            pass
    return None


# ═════════════════════════════════════════════════════════════════════
#  单例
# ═════════════════════════════════════════════════════════════════════
_GW: LLMGateway | None = None


def get_gateway(entitlement=None) -> LLMGateway:
    global _GW
    if _GW is None:
        _GW = LLMGateway(entitlement=entitlement)
    elif entitlement is not None and _GW._entitlement is None:
        _GW._entitlement = entitlement
    return _GW


if __name__ == "__main__":
    gw = get_gateway()
    print("平台默认模型:", PLATFORM_DEFAULT["model"])
    print("模型 key 是否配置:", "已配置" if PLATFORM_DEFAULT["api_key"]
          else "未配置")
    print("对外中转地址:", PLATFORM_RELAY_BASE or "（未配置，暂直连）")
    print("状态:", gw.status("default"))
