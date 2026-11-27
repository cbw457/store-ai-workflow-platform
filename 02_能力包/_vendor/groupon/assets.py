# -*- coding: utf-8 -*-
"""
群素材库 —— 海报图片、信任素材、信任条文案的可管理资产库。

⛔⛔⛔ **为什么需要素材库**（2026-11-23 第一性原理）
--------------------------------------------------------------------------
原问题：老板娘那张海报的主图是「豆包AI生成」的塑料肉
  → 群里一问就露馅 → 信任受损
  → 正确做法：**老板娘自己随手拍一张真实照片**
  → 但"随手拍"如果没有标准，拍出来还是不好看（逆光、糊、没主体）
  → ✅ 所以要给**极简的拍摄指引 + 存图 + 复用**的流程

⛔ **素材必须复用，不能每轮重拍**
  一张拍好的鸡的照片，可以用 20 轮。
  每轮重拍 = 老板娘的时间成本 = 她就不会坚持做。

所以这里管三件事：
  1. **商品照片**（每个商品 1-3 张，真实拍摄）
  2. **信任素材**（产地证明 / 检测报告 / 冷链说明）
  3. **文案素材**（产地、分级标准、储存方式、售后口径）

Author: groupon module
"""
from __future__ import annotations

import json
import re
import shutil
from dataclasses import dataclass, field, asdict
from pathlib import Path

ASSET_DIR = Path(r"C:\Users\cbw\Desktop\智能工作台\data\groupon\assets")
PHOTO_DIR = ASSET_DIR / "photos"
TRUST_DIR = ASSET_DIR / "trust"
ASSET_DIR.mkdir(parents=True, exist_ok=True)
PHOTO_DIR.mkdir(parents=True, exist_ok=True)
TRUST_DIR.mkdir(parents=True, exist_ok=True)

META_FILE = ASSET_DIR / "meta.json"


# ═════════════════════════════════════════════════════════════════════
# 拍摄指引（这是"随手拍"能拍好的关键）
# ═════════════════════════════════════════════════════════════════════
SHOOTING_GUIDE = """# 商品照片怎么拍（一次拍好，反复用）

⛔ **必须真实照片，不要 AI 生成**
AI 生成的肉：肥瘦比例不对、油光假、边缘像塑料 → 群里一问就露馅。

## 三条就够
1. **自然光**：在窗边或阳台拍，别用闪光灯（闪光灯让肉看起来像塑料）
2. **俯拍**：手机举正了往下拍，**整块货完整入镜**
   - 不要拍一半（群友会问"到底多少"）
   - 不要拍包装（生鲜要看货本身）
3. **带一点生活感**：旁边放个碗/筷子/砧板，比纯白背景更可信
   - 纯白背景像广告，厨房台面像"邻居发的"

## 拍几张
- 每个商品 **2 张**：一张整块（看货），一张切开的/近景（看品质）
- 一次拍一批（把所有货摆一起拍一张）→ 可以放海报底部当"今日到货"

## 忌
- ❌ 修图调色（肉色一旦调得不真实，懂行的一眼看出）
- ❌ 加滤镜/加暖光
- ❌ 网上找的图（版权风险 + 不是这一批货）
- ❌ 用上一批的旧照（货不一样 = 客诉）

## 存哪
把照片丢进：`%s`
文件名用商品名，例如 `纯肉扇子骨.jpg`。
工具会自动认。
""" % str(PHOTO_DIR)


# ═════════════════════════════════════════════════════════════════════
# 素材库
# ═════════════════════════════════════════════════════════════════════
@dataclass
class AssetMeta:
    """一个商品的素材元数据。"""
    name: str
    photos: list[str] = field(default_factory=list)     # 照片路径（实拍）
    # ⛔⛔⛔ **网图（2026-11-23 用户提出并实现）**
    #   用户原话：「他说卖苹果，你就找网上的苹果生成海报呗」
    #   ✅ 但网图只对**标准品**成立（外观不随批次变）
    #   ⛔ 生鲜看货品类一律走实拍（别的批次 = 图货不符 = 虚假宣传）
    web_photos: list[str] = field(default_factory=list)  # 网上找的图（带溯源）
    origin: str = ""          # 产地（要真实）
    standard: str = ""       # 分级标准（要真实）
    storage: str = ""        # 储存方式
    trust_note: str = ""     # 一句话信任说明
    note: str = ""
    # ⛔⛔⛔ **照片是否已被人工确认对应该商品**（2026-11-23 实测踩到）
    #    原来：照片靠文件名自动匹配 → 名字写错就硬套
    #    实测：把"带肉扇子骨"的照片命名成"纯肉扇子骨" → 海报上出现
    #          **牛肋条的图 + 牛肋条的价格**，配"纯肉扇子骨"的标题
    #    → **图不对货** → 比没图糟糕得多（虚假宣传）
    #    ✅ 修法：照片默认**未确认**，必须显式确认才进海报
    photos_confirmed: bool = False

    def to_dict(self) -> dict:
        return asdict(self)


class AssetLibrary:
    """素材库（meta.json + photos/ 目录）。"""

    def __init__(self, meta_file: Path = META_FILE):
        self.meta_file = meta_file
        self.items: dict[str, AssetMeta] = self._load()

    def _load(self) -> dict[str, AssetMeta]:
        if not self.meta_file.exists():
            return {}
        try:
            raw = json.loads(self.meta_file.read_text(encoding="utf-8"))
        except Exception:
            return {}
        out = {}
        for k, v in raw.items():
            try:
                out[k] = AssetMeta(**v)
            except TypeError:
                out[k] = AssetMeta(name=k, **{kk: vv for kk, vv in v.items()
                                              if kk != "name"})
        return out

    def save(self) -> None:
        self.meta_file.write_text(
            json.dumps({k: v.to_dict() for k, v in self.items.items()},
                       ensure_ascii=False, indent=2), encoding="utf-8")

    # ── 照片 ──
    def add_photo(self, name: str, src: Path | str) -> str:
        """登记一张商品照片（复制进素材库）。"""
        src = Path(src)
        if not src.exists():
            raise FileNotFoundError(src)
        am = self.items.get(name) or AssetMeta(name=name)
        dst = PHOTO_DIR / f"{name}{src.suffix}"
        if src.resolve() != dst.resolve():
            shutil.copy2(src, dst)
        am.photos.append(str(dst))
        self.items[name] = am
        self.save()
        return str(dst)

    def scan_photos(self) -> int:
        """
        扫描照片目录，自动按文件名匹配商品（老板娘直接把图丢进去就行）。

        ⛔ **降低使用门槛的关键**：不该要求她填表
        → 她只要把手机拍的图丢进文件夹、名字改成商品名 → 工具自动认

        ⛔⛔⛔ **顺带清理「指向已删除文件」的记录**（2026-11-23 实测踩到）
        删了照片但元数据还在 → 报告里显示"1 张" → 实际文件没了
        → 以为有图 → 海报渲染时找不到 → 静默变成无图 → 以为图能用了
        """
        n = 0
        for f in PHOTO_DIR.iterdir():
            if f.suffix.lower() not in (".jpg", ".jpeg", ".png", ".webp"):
                continue
            stem = f.stem
            am = self.items.get(stem) or AssetMeta(name=stem)
            if str(f) not in am.photos:
                am.photos.append(str(f))
                # ⛔ **不自动标记 confirmed** —— 必须人工确认
                #    文件名可能写错 → 自动用会图不对货
                am.photos_confirmed = False
                self.items[stem] = am
                n += 1
        # 清理失效引用
        for name in list(self.items):
            am = self.items[name]
            alive = [p for p in am.photos if Path(p).exists()]
            if alive != am.photos:
                am.photos = alive
                if not alive:
                    am.photos_confirmed = False
                self.items[name] = am
        if n:
            self.save()
        else:
            self.save()
        return n

    # ── 元数据 ──
    def set_meta(self, name: str, **fields) -> AssetMeta:
        am = self.items.get(name) or AssetMeta(name=name)
        for k, v in fields.items():
            if v is not None and hasattr(am, k):
                setattr(am, k, v)
        self.items[name] = am
        self.save()
        return am

    # ── 提供给引擎 ──
    def poster_images(self, only_confirmed: bool = True) -> dict[str, str]:
        """
        商品名 → 首张图路径（给海报引擎用）。

        ⛔⛔⛔ **三级来源优先级**（2026-11-23）
        ① 实拍（已人工确认）—— 最可信，永远优先
        ② 网图（已过四道闸 + 落库溯源）—— 只给标准品
        ③ 都没有 → 该品无图 → 海报走「全有或全无」规则

        ⛔⛔⛔ **默认只返回「已人工确认」的实拍照**（2026-11-23）
        ⛔ 原因：文件名匹配会错配（"带肉扇子骨"的文件被当成"纯肉扇子骨"）
        ⛔      → 海报上出现**图不对货** → 虚假宣传，比没图糟得多
        ✅ 确认方式：python run.py assets --confirm "纯肉扇子骨"
        """
        out = {}
        for name, am in self.items.items():
            if only_confirmed and not am.photos_confirmed:
                # 实拍未确认 → 退到网图（网图已过自动闸）
                for wp in am.web_photos:
                    if Path(wp).exists():
                        out[name] = wp
                        break
                continue
            if am.photos:
                p = am.photos[0]
                if Path(p).exists():
                    out[name] = p
        return out

    def poster_images_matched(self, product_names: list[str],
                              only_confirmed: bool = True) -> dict[str, str]:
        """
        按海报品名列表取图（走 match_asset 模糊匹配）。

        ⛔ 键用**海报里的原始品名** → 海报引擎能直接对上
        """
        base = self.poster_images(only_confirmed=only_confirmed)
        out = {}
        for pn in product_names:
            if pn in base:
                out[pn] = base[pn]
                continue
            k = self.match_asset(pn)
            if k and k in base:
                out[pn] = base[k]
        return out

    def match_asset(self, product_name: str) -> str | None:
        """
        把海报里的品名匹配到素材库的键。

        ⛔⛔⛔ **必须做模糊匹配**（2026-11-23 实测踩到）
        海报里的品名带规格后缀：「抽纸 3层×24包」
        素材库登记的键是：  「抽纸」
        → 精确匹配失败 → 图找不到 → missing_photos 全空 → **图白找了**

        ✅ 匹配规则（按优先级）：
           1. 精确相等
           2. 去掉规格后缀后相等（去掉数字/单位/×/空格）
           3. 素材库键是海报品名的前缀，且长度 ≥2（"抽纸" ⊂ "抽纸 3层×24包"）
        ⛔⛔ 但**不能反向匹配**（"苹果" ⊄ "苹果手机"）
           → 反向会把图给错品 → 图不对货
        """
        name = (product_name or "").strip()
        if not name:
            return None
        if name in self.items:
            return name
        norm = lambda s: re.sub(r"[0-9０-９xX×\s\.\-－_/、()（）]+", "", s or "")
        n_name = norm(name)
        # 2. 去规格后相等
        for k in self.items:
            if norm(k) == n_name and n_name:
                return k
        # 3. 前缀包含（键是品名的前缀）
        for k in self.items:
            if len(norm(k)) >= 2 and n_name.startswith(norm(k)):
                return k
        return None

    def image_source_of(self, name: str) -> str:
        """这个商品当前用的图是哪一级来源：real / web / none。"""
        am = self.items.get(name)
        if not am:
            return "none"
        if am.photos_confirmed and am.photos and Path(am.photos[0]).exists():
            return "real"
        for wp in am.web_photos:
            if Path(wp).exists():
                return "web"
        return "none"

    def add_web_photo(self, name: str, src: Path | str) -> str:
        """登记一张网图（已过 web_images.py 的四道闸）。"""
        src = Path(src)
        if not src.exists():
            raise FileNotFoundError(src)
        am = self.items.get(name) or AssetMeta(name=name)
        if str(src) not in am.web_photos:
            am.web_photos.append(str(src))
        self.items[name] = am
        self.save()
        return str(src)

    def origins(self) -> dict[str, str]:
        return {k: v.origin for k, v in self.items.items() if v.origin}

    def standards(self) -> dict[str, str]:
        return {k: v.standard for k, v in self.items.items() if v.standard}

    def storages(self) -> dict[str, str]:
        return {k: v.storage for k, v in self.items.items() if v.storage}

    def trust_items(self) -> list[str]:
        """收集可用的信任条（**只收真实存在的**）。"""
        out = []
        seen = set()
        for am in self.items.values():
            for t in (am.trust_note,):
                if t and t not in seen:
                    seen.add(t)
                    out.append(t)
        return out[:5]

    def confirm(self, name: str) -> bool:
        """
        人工确认照片确实对应这个商品。

        ⛔⛔⛔ **必须人工确认**（2026-11-23 实测踩到）
        实测：文件名自动匹配 → "带肉扇子骨"的照片被当成"纯肉扇子骨"
          → 海报上出现**牛肋条的图 + 牛肋条的价格**，配"纯肉扇子骨"标题
          → **图不对货 = 虚假宣传** → 比没图糟糕得多
        ✅ 所以：照片默认未确认 → 人工看一眼 → 确认 → 才进海报
        """
        am = self.items.get(name)
        if not am or not am.photos:
            return False
        am.photos_confirmed = True
        self.items[name] = am
        self.save()
        return True

    def report(self) -> str:
        L = ["# 素材库现状", ""]
        L.append("| 商品 | 实拍 | 网图 | 当前用图 | 产地 | 分级标准 | 储存 | 信任说明 |")
        L.append("|---|---|---|---|---|---|---|---|")
        for name, am in sorted(self.items.items()):
            mark = "✅" if am.photos_confirmed else "⏳ 待确认"
            src_tag = {"real": "🟢 实拍", "web": "🔵 网图",
                       "none": "— 无图"}.get(self.image_source_of(name), "—")
            L.append(f"| {name} | {len(am.photos)} 张 {mark} | {len(am.web_photos)} 张 "
                     f"| {src_tag} "
                     f"| {am.origin or '—'} "
                     f"| {am.standard or '—'} | {am.storage or '—'} "
                     f"| {am.trust_note or '—'} |")
        unconfirmed = [k for k, v in self.items.items()
                       if v.photos and not v.photos_confirmed]
        if unconfirmed:
            L.append("")
            L.append(f"⏳ **照片待人工确认**：{'、'.join(unconfirmed)}")
            L.append("   → 看一眼图对不对货，确认后执行：")
            L.append("     python run.py assets --confirm '商品名'")
            L.append(f"   → ⛔ 不确认就不会进海报（避免图不对货）")
        missing = [k for k, v in self.items.items() if not v.photos]
        if missing:
            L.append("")
            L.append(f"📷 **还没有照片**：{'、'.join(missing)}")
            L.append(f"   → 把手机拍的图丢进 `{PHOTO_DIR}`，文件名=商品名")
        return "\n".join(L)


if __name__ == "__main__":
    lib = AssetLibrary()
    n = lib.scan_photos()
    print(f"扫描到 {n} 张新照片")
    print(lib.report())
    print()
    print("=" * 60)
    print(SHOOTING_GUIDE)
