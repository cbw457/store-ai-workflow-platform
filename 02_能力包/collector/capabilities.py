# -*- coding: utf-8 -*-
"""
能力包 · 群消息采集（只读）
============================

⛔⛔⛔ **只读，绝不发送** ⚠️⚠️⚠️

这是平台最容易出事的地方，所以把话说死：

1. **技术上**：微信 4.2 本地库**加密**（文件头不是 SQLite format 3），
   界面**自绘**（UIA 树只有 2 个空 Pane）→ 拿不到消息控件，也发不出去
2. **法务上**：腾讯 2026-Q2 封号行动干掉了所有第三方个人号 bot 框架
   （Gewechat 归档、wcferry 归档、ntchat 仓库 404、itChat 2023 就封了）
   官方 iLink **在普通微信群里收不到群消息**
3. **风险不对称**：
   - 全自动发 → 群发/自动@全体 = 极高封号风险 → **这个群封一次就没了**
   - 只读采集 → PrintWindow 抓屏幕 + OCR（实测置信度 0.97–1.00）
     = **只读屏幕零封号风险**

所以本能力只做：**把群里看到的报数/回应读出来，做成结构化数据**。
发送永远由人点。

⛔ 复用：直接调用已验证的 groupon/collector.py（OCR 采集）+ orders.py（报数解析）
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "01_平台核心"))

from capability import Capability, CapabilityResult, RunContext  # noqa: E402

_GROUPON = Path(r"C:\Users\cbw\Desktop\智能工作台\backend\pipeline\groupon")


class GroupCollector(Capability):
    id = "collector.group_read"
    name = "群消息只读采集"
    category = "采集"
    desc = ("抓取当前微信群窗口的可见消息（PrintWindow + OCR，只读），"
            "解析成报数/回应数据。⛔ 绝不发送任何消息。")
    inputs = ["window_title"]
    outputs = ["group_messages", "orders_raw"]
    status = "ready"

    def run(self, ctx: RunContext, inputs: dict) -> CapabilityResult:
        if not _GROUPON.is_dir():
            return CapabilityResult(
                ok=False, error=f"采集模块不可用（找不到 {_GROUPON}）")

        # ⛔ 采集是**副作用操作**（读屏幕），必须由人在场时启动
        if ctx.opts.get("dry_run"):
            return CapabilityResult(
                ok=True,
                outputs={"group_messages": [], "orders_raw": []},
                degrade="dry_run 模式：不读屏幕")

        try:
            import collector as gc
        except Exception as e:
            return CapabilityResult(
                ok=False, error=f"采集模块导入失败: {type(e).__name__}: {e}")

        title = inputs.get("window_title") or ctx.inputs.get("window_title") or ""
        try:
            msgs = gc.collect_messages(target_title=title) \
                if hasattr(gc, "collect_messages") else []
        except Exception as e:
            return CapabilityResult(
                ok=False,
                error=f"采集失败（{type(e).__name__}: {e}）",
                notes=[{"hint": "需要微信窗口在前台可见，且需手动切到目标群"}])

        texts = []
        for m in (msgs or []):
            t = m.get("text") if isinstance(m, dict) else str(m)
            if t:
                texts.append(t)
        ctx.note("collect", messages=len(texts))
        return CapabilityResult(
            ok=True,
            outputs={"group_messages": texts, "orders_raw": "\n".join(texts)},
            notes=[{"messages": len(texts)}])


class OrderParser(Capability):
    """把群消息里的报数解析成结构化订单。"""

    id = "collector.parse_orders"
    name = "报数解析"
    category = "采集"
    desc = "从群消息里解析「谁要什么、多少」，歧义标待确认，绝不猜"
    inputs = ["orders_raw", "products"]
    outputs = ["orders", "need_confirm"]
    status = "ready"

    def run(self, ctx: RunContext, inputs: dict) -> CapabilityResult:
        if not _GROUPON.is_dir():
            return CapabilityResult(
                ok=False, error=f"解析模块不可用（找不到 {_GROUPON}）")
        try:
            import orders as od
        except Exception as e:
            return CapabilityResult(
                ok=False, error=f"订单模块导入失败: {type(e).__name__}: {e}")

        raw = inputs.get("orders_raw") or ""
        if not raw:
            return CapabilityResult(ok=True, outputs={"orders": [],
                                                    "need_confirm": []})

        products = inputs.get("products") or []
        parsed = []
        need = []
        try:
            for line in str(raw).split("\n"):
                line = line.strip()
                if not line:
                    continue
                r = od.parse_order_line(line, products) \
                    if hasattr(od, "parse_order_line") else None
                if r is None:
                    continue
                if isinstance(r, dict):
                    if r.get("need_confirm") or r.get("status") == "need_confirm":
                        need.append(r)
                    else:
                        parsed.append(r)
        except Exception as e:
            ctx.warn(f"报数解析部分失败: {e}")

        # ⛔ 汇总必须含待确认量的下限（否则备货少算 → 缺货赔付）
        return CapabilityResult(
            ok=True,
            outputs={"orders": parsed, "need_confirm": need},
            notes=[{"ok": len(parsed), "need_confirm": len(need)}])


class ClipboardSender(Capability):
    """
    复制到剪贴板（⛔ **不发送**）。

    ⛔⛔⛔ **平台铁律的代码化**
    《微信外部链接内容管理规范》2.9 / 《个人账号使用规范》12.3 禁止
    「批量或高频次发送的、由机器生成的」内容；
    《腾讯微信软件许可及服务协议》7.3：AI 输出不保证准确，用户自行担责。

    → 所以平台**只把内容放进剪贴板**，老板自己看一眼、自己点发送。
    → 这一步看起来"少做了一半"，其实是这个产品能不能用的分界线。
    """

    id = "collector.to_clipboard"
    name = "复制到剪贴板"
    category = "采集"
    desc = "把文案/通知复制到剪贴板，⛔ **不自动发送**（微信法规红线）"
    inputs = ["text"]
    outputs = ["copied"]
    status = "ready"

    def run(self, ctx: RunContext, inputs: dict) -> CapabilityResult:
        text = inputs.get("text") or ""
        if not text:
            return CapabilityResult(ok=False, error="没有内容可复制")
        try:
            import subprocess
            # Windows clip 命令
            p = subprocess.run(["clip"], input=text.encode("utf-16-le"),
                               capture_output=True, timeout=10)
            if p.returncode != 0:
                raise RuntimeError(f"clip 返回 {p.returncode}")
        except Exception as e:
            return CapabilityResult(
                ok=False,
                error=f"复制到剪贴板失败: {type(e).__name__}: {e}",
                notes=[{"hint": "可手动复制面板里的内容"}])
        return CapabilityResult(ok=True, outputs={"copied": True},
                                notes=[{"chars": len(text)}])


CAPABILITIES = [GroupCollector(), OrderParser(), ClipboardSender()]
