# -*- coding: utf-8 -*-
"""
可售行业包目录（生成器）
==========================

⭐ 为什么要有这个文件
────────────────────
「平台里有许多公用东西，但某几个行业的定制化功能还不错，
  我想用，我可以选择购买增值服务」—— 这是用户明确的产品形态。

→ 平台方在这里定义**卖什么**：
   · 每个包的 id / 名称 / 说明 / 包含哪些插件 / 解锁哪些权益 / 最低档位
→ 商家在「行业功能包」页看到目录，点了「购买并启用」就装上。

⛔ **价格不写在这里**
   用户明确「定价不归我管」→ 这里只写 `price_hint` 的占位文案，
   实际价格由平台方在 `pack_catalog.json` 里配置。

⚠️ **包目录 ≠ 插件**
   目录（catalog）是「菜单」，插件（plugins）是「货」
   → 目录里可以先上架一个包，但货还没做好 → 商家点了会提示「即将上线」
   → 避免「卖了个空壳」被投诉
"""

from __future__ import annotations

import json
import os
from pathlib import Path

try:
    import yaml
    _YAML_OK = True
except ImportError:                                     # pragma: no cover
    _YAML_OK = False

DATA_DIR = Path(os.environ.get("APPDATA", str(Path.home()))) / "SocialGroupAI"
# ⛔⛔⛔ **路径深度要数对**（2026-11-24 实测踩了两次）
#    本文件在 `01_平台核心/pack_catalog.py`
#    → parent        = `01_平台核心`
#    → parent.parent = `社群AI智能体平台`（平台根）✅
#    → parent.parent.parent = **桌面**（错！找不到 02_能力包 → 目录永远空）
#    ⚠️ 我曾在这里"修正"成 parent.parent.parent → 反而更错
PLATFORM_ROOT = Path(__file__).resolve().parent.parent
BUILTIN_PACKS_DIR = PLATFORM_ROOT / "02_能力包"


def _read_manifest(pkg_dir: Path) -> dict | None:
    mf = pkg_dir / "manifest.yaml"
    if not mf.exists():
        return None
    try:
        data = (yaml.safe_load(mf.read_text(encoding="utf-8"))
                if _YAML_OK else json.loads(mf.read_text(encoding="utf-8")))
    except Exception:
        return None
    return data if isinstance(data, dict) else None


def scan_builtin_packs() -> list[dict]:
    """
    扫描 02_能力包/ 里带 manifest.yaml 的目录 → 生成可售包条目。

    ⭐ **单一事实来源**：包的元信息在 manifest.yaml 里，
       这里只做「发现 + 补充商业信息」，不重复维护。
    """
    out = []
    if not BUILTIN_PACKS_DIR.is_dir():
        return out
    for d in sorted(BUILTIN_PACKS_DIR.iterdir()):
        if not d.is_dir() or d.name.startswith(("_", ".")):
            continue
        m = _read_manifest(d)
        if not m:
            continue
        # ⛔ 只有 source=official 的才是「可售的官方行业包」
        if m.get("source") != "official":
            continue
        out.append({
            "id": m.get("id", d.name),
            "name": m.get("name", d.name),
            "icon": m.get("icon", "🧰"),
            "summary": m.get("summary", ""),
            "detail": m.get("detail", ""),
            "price_hint": "增值服务（价格由平台方设定）",
            "requires": m.get("requires_pack_level", ""),
            "includes": [d.name],
            "entitlements": [m.get("requires", "")] if m.get("requires") else [],
            "tags": m.get("tags", []),
            "ready": True,
        })
    return out


# ⛔ 额外商业描述（tagline、卖点）—— 与 manifest 分离，便于运营改文案
PACK_COPY: dict[str, dict] = {
    "pack.retail": {
        "tags": ["便利店", "商超", "超市", "社区店"],
        "detail": ("临期分级与折扣建议（按剩余天数给折扣区间）· "
                   "门店坪效与转化拆解（定位卡在哪一环）· "
                   "SKU 精简建议（找出滞销占位的货）"),
        "price_hint": "增值服务（价格由平台方设定）",
    },
    "pack.bakery": {
        "tags": ["烘焙", "甜品", "蛋糕", "面包"],
        "detail": ("配方克重与成本换算（算清单份毛利）· "
                   "当日售罄率与明日产量建议 · "
                   "保质期标签生成（按国标必填项校验）· "
                   "定制蛋糕订单板（尺寸/口味/写字/交付时间）"),
        "price_hint": "增值服务（价格由平台方设定）",
    },
    "pack.fitness": {
        "tags": ["健身", "瑜伽", "健身房", "私教"],
        "detail": ("团课容量与候补（满员自动补位）· "
                   "课包核销与冻结（冻结和消费分开记）· "
                   "器械安全巡检（一次事故等于关门）· "
                   "体测档案与目标追踪（用数据证明效果）"),
        "price_hint": "增值服务（价格由平台方设定）",
    },
    "pack.pet": {
        "tags": ["宠物", "猫狗", "洗护", "寄养"],
        "detail": ("宠物档案与体况（品种体重区间对照）· "
                   "洗护驱虫周期提醒（一只一个周期）· "
                   "寄养笼位与洗护工位占用（节假日不超订）"),
        "price_hint": "增值服务（价格由平台方设定）",
    },
    "pack.autoservice": {
        "tags": ["汽修", "洗车", "汽车", "新能源"],
        "detail": ("车辆档案与保养提醒（VIN 为主键）· "
                   "工单报价（工时+配件拆开，报价透明）· "
                   "新能源高压作业安全检查（GB/T 47439-2026）"),
        "price_hint": "增值服务（价格由平台方设定）",
    },
    "pack.parenting": {
        "tags": ["母婴", "亲子", "奶粉", "童装"],
        "detail": ("宝宝档案与月龄发育对照 · "
                   "疫苗与体检时间表（逾期提醒）· "
                   "商品组合搭配（按月龄推荐奶粉+纸尿裤组合）"),
        "price_hint": "增值服务（价格由平台方设定）",
    },
    "pack.homestay": {
        "tags": ["民宿", "旅宿", "酒店", "客栈"],
        "detail": ("房态日历与超卖检测 · "
                   "多渠道分销对账（找出对不上的账）· "
                   "淡旺季定价区间参考（最终价由你定）"),
        "price_hint": "增值服务（价格由平台方设定）",
    },
    "pack.training": {
        "tags": ["教育", "培训", "教培", "课程"],
        "detail": ("试听转化漏斗（定位流失最大的环节）· "
                   "课时核销与退费核算（法释〔2025〕4号要求提供余额证据）· "
                   "教师课酬核算 · 出勤与缺勤预警"),
        "price_hint": "增值服务（价格由平台方设定）",
    },
    "pack.catering": {
        "tags": ["餐饮", "快餐", "火锅", "烧烤", "堂食", "外卖"],
        "detail": (
            "翻台预测与排班建议 · 菜品毛利与 ABC 分级 · 留样与效期台账"
            "（GB 31654-2021 强标）· 反食品浪费提醒（GB/T 42966-2023）\n"
            "解决餐饮老板最痛的：忙闲估不准、看着赚钱其实亏钱、"
            "抽查时拿不出留样、小份菜没人提供。"),
        "price_hint": "增值服务（价格由平台方设定）",
    },
    "pack.beauty": {
        "tags": ["美业", "美容", "美发", "美甲", "皮肤管理"],
        "detail": (
            "预付卡法定台账 · 卡项合规判定（法释〔2025〕4 号）· "
            "技师排班与工位 · 疗程到期与余额闲置提醒 · 化妆品批次与消杀记录\n"
            "⭐ **合规刚需**：最高法司法解释明确点名「理发、美容」，"
            "「卡丢了不补」「概不退款」这类约定**无效**，"
            "余额台账必须是可导出的法定证据级记录。"),
        "price_hint": "增值服务（价格由平台方设定）",
    },
    "pack.fresh": {
        "tags": ["生鲜", "社区团购", "水果", "蔬菜"],
        "detail": (
            "产地分级（GB/T 30763）· 损耗率归因 · 批次溯源（GB/T 29373）· "
            "次日预订排期 · 农残检测报告归档 · 坏果赔付判定\n"
            "解决生鲜老板最痛的三件事：卖相定级有依据、损耗亏在哪查得出、"
            "顾客问「这批哪来的」答得上来。"),
        "price_hint": "增值服务（价格由平台方设定）",
    },
}


def build_catalog() -> list[dict]:
    """生成完整的可售包目录（内置扫描 + 商业文案覆盖）。"""
    packs = scan_builtin_packs()
    for p in packs:
        copy = PACK_COPY.get(p["id"])
        if copy:
            p.update({k: v for k, v in copy.items() if v})
    return packs


def install_catalog(data_dir: Path | None = None,
                    overwrite: bool = False) -> dict:
    """
    把目录写入 pack_catalog.json。

    ⛔ **不覆盖商家已有目录**（除非 overwrite=True）
       → 平台方更新了包，但不能把商家已经买过的记录冲掉
    """
    d = Path(data_dir) if data_dir else DATA_DIR
    d.mkdir(parents=True, exist_ok=True)
    path = d / "pack_catalog.json"

    packs = build_catalog()
    if path.exists() and not overwrite:
        try:
            old = json.loads(path.read_text(encoding="utf-8"))
            existing = {p["id"]: p for p in old.get("packs", [])}
            for p in packs:
                # 保留商家侧可能改过的价格/描述
                if p["id"] in existing:
                    for k in ("price_hint", "detail", "requires"):
                        if existing[p["id"]].get(k):
                            p[k] = existing[p["id"]][k]
            packs = list(existing.values()) + [
                p for p in packs if p["id"] not in existing]
        except Exception:
            pass

    path.write_text(json.dumps({"packs": packs}, ensure_ascii=False, indent=2),
                    encoding="utf-8")
    return {"ok": True, "count": len(packs), "path": str(path),
            "packs": [p["id"] for p in packs]}


if __name__ == "__main__":
    r = install_catalog(overwrite=True)
    print("可售包目录已写入:", r["path"])
    print("包数量:", r["count"])
    for p in build_catalog():
        print(f"  {p['id']:<16} {p['name']:<18} {p['icon']}  "
              f"含 {len(p['includes'])} 个插件")
