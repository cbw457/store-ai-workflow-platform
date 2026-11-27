# -*- coding: utf-8 -*-
"""
飞书内部投递（需求回通知专用）
=============================

⭐ **2026-11-25 验收确认**：
   「需求回通知只输出清单推送到平台内部飞书，**不直接推送商家**；
     回访标记后执行 mark_notified。」

⛔⛔⛔ **本模块的三条不可越过的边界**
   1. **只推平台内部飞书群**（webhook 白名单校验）
      → 绝不推给商家、绝不进商家可见的任何界面
   2. **推送内容不含商家敏感信息**
      → 只推：需求摘要、命中服务、提交次数、需求 id
      → 不推：商家姓名、联系方式、经营数据
      → 商家身份用**脱敏代号**（如 `T-8f3a`）
   3. **推送失败不影响主流程**
      → 投递失败只记日志，绝不阻断问答/需求采集

接入方式：**飞书自定义机器人 Webhook**
  · 平台方在飞书建群 → 添加"自定义机器人" → 拿 webhook URL
  · URL 存 `07_知识库/settings.json` 的 `feishu.webhook`（或环境变量）
  · ⛔ **绝不把 webhook 写进源码**
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SETTINGS_FILE = ROOT / "07_知识库" / "settings.json"

#: ⛔ **允许推送的飞书域名**（防 webhook 被改成任意地址 → 数据外泄）
ALLOWED_HOSTS = ("open.feishu.cn", "open.larksuite.com")


class FeishuDelivery:
    """飞书自定义机器人投递（内部群专用）。"""

    def __init__(self, webhook: str = "", timeout: int = 15):
        self.webhook = (webhook or self._load_webhook() or "").strip()
        self.timeout = timeout
        self.last_error = ""
        self.last_ok = False

    # ── 配置读取 ──
    def _load_webhook(self) -> str:
        """⛔ 优先级：环境变量 > settings.json > 空（不发）"""
        w = (os.environ.get("FEISHU_WEBHOOK")
             or os.environ.get("FEISHU_BOT_WEBHOOK") or "").strip()
        if w:
            return w
        try:
            if SETTINGS_FILE.exists():
                raw = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
                return str(((raw.get("feishu") or {}).get("webhook") or "")
                           ).strip()
        except Exception:
            pass
        return ""

    @property
    def configured(self) -> bool:
        return bool(self.webhook)

    def _check_url(self) -> tuple[bool, str]:
        """
        ⛔ **webhook 地址白名单校验**（数据不外流的第一道闸）

        只允许飞书官方域名 → 即使 settings.json 被改，
        也无法把商家数据推到第三方服务器。
        """
        if not self.webhook:
            return False, "未配置 webhook"
        if not self.webhook.startswith("https://"):
            return False, "webhook 必须用 https"
        host = ""
        try:
            from urllib.parse import urlparse
            host = urlparse(self.webhook).netloc.lower()
        except Exception:
            return False, "webhook 地址无法解析"
        if not any(host == h or host.endswith("." + h)
                   for h in ALLOWED_HOSTS):
            return False, f"webhook 域名不在白名单：{host}"
        return True, ""

    # ── 投递 ──
    def send_text(self, text: str, title: str = "平台通知") -> dict:
        """
        推送一条文本消息。

        返回 {"ok":bool, "error":str}
        ⛔ **失败不抛异常**（调用方不能被拖垮）
        """
        ok, why = self._check_url()
        if not ok:
            self.last_error = why
            self.last_ok = False
            return {"ok": False, "error": why}
        payload = {
            "msg_type": "text",
            "content": {"text": f"【{title}】\n{text}"},
        }
        try:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            req = urllib.request.Request(
                self.webhook, data=data,
                headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                body = r.read().decode("utf-8", "replace")
            try:
                j = json.loads(body)
            except Exception:
                j = {}
            # 飞书返回 code 0 才是成功；非 0 也算失败
            if j.get("code") not in (0, None):
                self.last_error = str(j.get("msg") or body)[:200]
                self.last_ok = False
                return {"ok": False, "error": self.last_error}
            self.last_ok = True
            self.last_error = ""
            return {"ok": True}
        except Exception as e:
            self.last_error = f"{type(e).__name__}: {e}"[:200]
            self.last_ok = False
            return {"ok": False, "error": self.last_error}

    def send_demand_list(self, items: list[dict], title: str = "需求回告清单") -> dict:
        """
        ⭐ **推送「可回通知需求」清单到平台内部飞书群**

        ⛔⛔⛔ **内容脱敏（硬要求）**
          · 商家用**代号**（tenant 的哈希前 4 位），**不出现真实 tenant 名**
          · 需求原文**截断**（不推整段商家原话）
          · **不推任何商家联系方式/经营数据**
        """
        if not items:
            return {"ok": False, "error": "没有可回告的需求"}
        lines = [f"共 {len(items)} 条需求已具备回告条件：", ""]
        for i, it in enumerate(items[:20], 1):
            code = _mask_tenant(it.get("tenant") or "")
            text = (it.get("text") or "")[:40]
            svc = "、".join(m.get("service_id", "")
                            for m in (it.get("matched_services") or []))
            lines.append(f"{i}. [{code}] {text}")
            lines.append(f"   命中服务：{svc or '—'} ｜ 提交次数：{it.get('hits', 1)}"
                         f" ｜ id={it.get('demand_id')}")
        if len(items) > 20:
            lines.append(f"…… 另有 {len(items) - 20} 条")
        lines.append("")
        lines.append("⛔ 本清单仅供平台方内部处理，请勿直接转发给商家。")
        lines.append("回访后在后台执行「标记已回告」即可。")
        return self.send_text("\n".join(lines), title)


def _mask_tenant(tenant: str) -> str:
    """
    ⛔ **商家代号脱敏**（内部飞书群里也不出现真实 tenant 名）

    → `shop_042` → `T-042a`
    → 不可逆（不存映射）→ 群里看到代号也不知道是谁
    → 需要精确回访时，平台方在后台列表里按 id 查
    """
    import hashlib
    h = hashlib.sha256((tenant or "").encode("utf-8")).hexdigest()
    return f"T-{h[:4]}"


#: 模块级单例
_FEISHU: FeishuDelivery | None = None


def get_feishu() -> FeishuDelivery:
    global _FEISHU
    if _FEISHU is None:
        _FEISHU = FeishuDelivery()
    return _FEISHU
