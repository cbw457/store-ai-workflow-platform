# -*- coding: utf-8 -*-
"""
能力包 · 图层海报
================

⛔⛔⛔ **架构铁律：文字与价格全部图层叠加，绝不让 AI 生成** ⚠️⚠️⚠️

三条理由：
1. **AI 生成的中文必乱码**（实测：价签、日期、中文全是错的）
2. **《明码标价和禁止价格欺诈规定》第十三条**：海报是**法定价格展示面**
   → 价格必须准确、清楚、明白 → 图层叠加才能保证像素级正确
3. **AI 生成的商品主体 = 塑料肉** → 货不对板 → 虚假宣传

所以本能力的架构：
    真照片（商品主体）+ AI 背景（可选）+ 图层文字价格
    ↓
    HTML 模板 → Chrome headless → PNG
    ↓
    WCAG 2.2 AA 对比度自检（正文 ≥4.5:1，大字号 ≥3:1）
    价格合规自检（划线价须有依据 / 不得低于结算价）

⛔ **复用而非重造**：直接 import 已有 groupon 的 poster_engine
   （2026-11-23 已验证：WCAG 对比度自检、划线价合规检查、
     AI 图检测、图层化价格排版、Chrome headless 渲染、136 条回归全过）
"""

from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path

# ⛔ 复用已验证的 groupon 海报引擎
# ⛔⛔⛔ **vendor 目录（平台内自带）优先于外部路径**（2026-11-24 实测）
#    原来指向 `C:\Users\cbw\Desktop\智能工作台\backend\pipeline\groupon`
#    → 打包成 exe 时那个路径**不存在** → 海报渲染直接空
#    → 现在改成平台内 `02_能力包/_vendor/groupon` → 打包时一起带走
#    （外部路径作为兜底，开发时仍可用）
_VENDOR = Path(__file__).resolve().parent.parent / "_vendor" / "groupon"
_GROUPON = _VENDOR if _VENDOR.is_dir() else Path(
    r"C:\Users\cbw\Desktop\智能工作台\backend\pipeline\groupon")
if str(_GROUPON) not in sys.path:
    sys.path.insert(0, str(_GROUPON))

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "01_平台核心"))

from capability import Capability, CapabilityResult, RunContext  # noqa: E402

OUT_DIR = Path(os.environ.get(
    "AGENT_OUTPUT_DIR",
    str(Path(__file__).resolve().parent.parent.parent / "07_知识库" / "generated")))


def _load_poster_engine():
    """延迟加载 groupon 的 poster_engine（它有较重的依赖）。"""
    try:
        import poster_engine as pe
        return pe
    except Exception:
        return None


class LayeredPoster(Capability):
    id = "poster.layered_poster"
    name = "图层海报生成"
    category = "海报"
    desc = ("真照片 + 可选 AI 背景 + 图层文字价格 → HTML/PNG；"
            "自带 WCAG AA 对比度自检 + 价格合规自检")
    inputs = ["facts", "photos", "bg_image", "copy_variants"]
    outputs = ["poster", "poster_checks"]
    gates = ["ad_law_9", "price_fake_strike", "ai_label"]
    status = "ready"

    def _materialize(self, p: str, ctx: RunContext) -> str:
        """
        把 base64 data URL 落成真实文件；已经是路径的原样返回。

        ⛔ 为什么要这一步（2026-11-24 实测）：
           浏览器上传只能传 data URL（base64），而海报引擎要的是**文件路径**
           （`<img src="file:///...">` 才能渲染）
           → 不转换 = 海报步骤必失败 = 整个链路断在最后一步
        """
        if not p:
            return ""
        if not str(p).startswith("data:"):
            return str(p)
        try:
            import base64
            head, _, b64 = str(p).partition(",")
            if not b64:
                return ""
            ext = ".jpg"
            low = head.lower()
            if "png" in low:
                ext = ".png"
            elif "webp" in low:
                ext = ".webp"
            d = OUT_DIR / f"upload_{ctx.run_id[:8]}_{abs(hash(p)) % 99999}{ext}"
            d.parent.mkdir(parents=True, exist_ok=True)
            d.write_bytes(base64.b64decode(b64))
            return str(d)
        except Exception as e:
            ctx.warn(f"照片解码失败：{e}")
            return ""

    def run(self, ctx: RunContext, inputs: dict) -> CapabilityResult:
        pe = _load_poster_engine()
        if pe is None:
            return CapabilityResult(
                ok=False, error="海报引擎不可用（poster_engine 导入失败）")

        raw = inputs.get("facts")
        if isinstance(raw, str):
            try:
                raw = json.loads(raw)
            except Exception:
                raw = {}
        raw = raw or {}

        photos = inputs.get("photos") or []
        if isinstance(photos, str):
            photos = [photos]
        # ⛔⛔⛔ **base64 data URL → 落盘**（2026-11-24 实测踩到）
        #    场景：商家从**浏览器**上传照片 → 前端只能传 data URL
        #         （base64 字符串，不是文件路径）
        #    原来直接 `Path(p).exists()` → 永远 False → "没有可用的商品照片"
        #    → 海报步骤失败 → 整个 run 状态 failed
        #    修法：识别 data:image/...;base64, 前缀 → 解码落盘到临时目录
        photos = [self._materialize(p, ctx) for p in photos]
        photos = [p for p in photos if p and Path(p).exists()]
        if not photos:
            return CapabilityResult(
                ok=False,
                error="没有可用的商品照片（⛔ 商品主体必须是真实照片，不能用 AI 生成）")

        product = raw.get("product") or Path(photos[0]).stem
        price = str(raw.get("price") or "")
        unit = raw.get("unit") or ""
        brand = raw.get("brand") or ""
        deadline = raw.get("deadline") or ""
        pickup = raw.get("pickup") or ""
        trust = raw.get("trust") or []
        if isinstance(trust, str):
            trust = [t for t in trust.replace("，", ",").split(",") if t.strip()]

        # ── 组装 PosterSpec ──
        try:
            from poster_engine import PosterItem, PosterSpec
        except Exception as e:
            return CapabilityResult(ok=False, error=f"海报数据结构导入失败: {e}")

        spec = PosterSpec()
        spec.brand = brand
        spec.title = "今日开团"
        spec.subtitle = "群内专享价 · 群里才有"
        spec.deadline = deadline
        spec.pickup = pickup
        spec.trust = list(trust)[:4]
        spec.notice = raw.get("after_sales") or ""
        # ⛔⛔⛔ **CTA 必须有**（2026-11-23 实测踩到）
        #    原来没设 → footer 里 deadline/pickup/cta/trust 全空
        #    → footer 变成一块空白色带 → **截单时间、取货点、信任条全看不见**
        #    → 海报只剩商品和价格，其他信息全丢
        #    ✅ CTA 措辞要含"怎么买"，但**不能重复截单时间**（同一句两遍很业余）
        spec.cta = raw.get("cta") or "群里报数直接订 · 报完等通知取货"
        # ⛔⛔⛔ **AI 背景图接进海报**（2026-11-24 新增）
        #    原来 bg_image 只是拿来做 has_ai 标记，**根本没进海报**
        #    → 商家花钱/花时间生成的背景图，在海报上看不见
        #    → 架构：背景图铺 header + 白色渐变蒙版 → 商品主体仍是真照片
        bg = inputs.get("bg_image") or ""
        if bg and Path(bg).exists():
            spec.bg_image = str(bg)
        spec.items = [PosterItem(
            name=product, price=price, unit=unit,
            image=photos[0], is_main=True,
        )]
        # ⛔ 划线价默认空 —— 填了必须有依据（总局56号令第十六条）
        if raw.get("original_price") and raw.get("price_basis"):
            spec.items[0].original_price = str(raw["original_price"])
            spec.items[0].price_basis = str(raw["price_basis"])

        # ── 自检 ──
        checks: list[str] = []
        checks += pe.check_contrast() or []
        checks += pe.check_trust_evidence(spec.trust) or []
        checks += pe.check_price_compliance(spec) or []
        checks += pe.check_layout() or []
        ai_warn = pe.check_ai_images(spec) or []
        checks += ai_warn

        # ── 渲染 ──
        OUT_DIR.mkdir(parents=True, exist_ok=True)
        base = OUT_DIR / f"poster_{ctx.run_id[:8]}"
        html_path = base.with_suffix(".html")
        png_path = base.with_suffix(".png")
        try:
            html = pe.render_html(spec)
            html_path.write_text(html, encoding="utf-8")
            pe.render_png(spec, png_path)
        except Exception as e:
            return CapabilityResult(
                ok=False, error=f"海报渲染失败: {type(e).__name__}: {e}")

        # ── AI 标识：AI 背景图必须标注 ──
        has_ai = bool(inputs.get("bg_image"))
        ai_label = ""
        if has_ai:
            ai_label = "AI 示意图"

        poster = {
            "png": str(png_path),
            "html": str(html_path),
            "brand": brand, "product": product, "price": price, "unit": unit,
            "deadline": deadline, "pickup": pickup,
            "trust": spec.trust, "notice": spec.notice,
            "has_ai_image": has_ai,
            "ai_label": ai_label,
            "photo": photos[0],
            "width": spec.width, "height": spec.height,
        }
        return CapabilityResult(
            ok=True,
            outputs={"poster": poster, "poster_checks": checks},
            notes=[{"checks": len(checks), "png": str(png_path)}])


class PosterComplianceCheck(Capability):
    """把海报里的文字抽出来，交给闸门引擎检查（闸门在编排器层统一跑）。"""

    id = "poster.extract_text"
    name = "海报文字提取"
    category = "海报"
    desc = "把海报规格里的所有可见文字抽出来，供合规闸门检查"
    inputs = ["facts", "poster"]
    outputs = ["poster_text"]
    status = "ready"

    def run(self, ctx: RunContext, inputs: dict) -> CapabilityResult:
        poster = inputs.get("poster") or {}
        if not isinstance(poster, dict):
            return CapabilityResult(ok=True, outputs={"poster_text": ""})
        parts = []
        for k in ("brand", "title", "subtitle", "deadline", "pickup",
                  "notice", "product", "price", "unit"):
            v = poster.get(k)
            if isinstance(v, str) and v.strip():
                parts.append(v)
        for t in (poster.get("trust") or []):
            if isinstance(t, str):
                parts.append(t)
        # ⛔ AI 图必须标注（标识办法）
        if poster.get("has_ai_image"):
            label = poster.get("ai_label") or ""
            if label:
                parts.append(label)
            else:
                ctx.warn("海报含 AI 图但未标注「AI 示意图」")
        return CapabilityResult(ok=True,
                                outputs={"poster_text": "\n".join(parts)})


CAPABILITIES = [LayeredPoster(), PosterComplianceCheck()]
