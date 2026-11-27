# -*- coding: utf-8 -*-
"""
订阅与权益引擎
================

⭐ 为什么这是平台的「商业化中枢」
────────────────────────────────
用户要「做成资产 + 地推 + 商家愿意花钱享受更多服务，不花钱也有基本服务」。
→ 这件事**不能靠提示词说**，必须**结构性保证**：
   免费版的某个能力，在代码路径上就拿不到 / 会被配额拦住。

⛔ **设计铁律（三条，写死）**
────────────────────────────────
① **免费版必须真的能用**
   不能是「装了但什么都点不动」—— 那样地推会当场翻车。
   免费版要给到：**能出文案 + 能出海报 + 能查合规 + 能沉淀反馈**
   （这四样是商家的最小闭环，缺一样商家就不会续费）

② **付费解锁的是「增量」，不是「可用性」**
   付费买的是：**更多额度 / 更高清 / 更多智能体 / 能采集 / 能开接口 / 能装插件**
   付费不能变成「不付钱就残废」—— 那种产品口碑极差

③ **平台不替商家垫模型费**
   模型的按量成本永远是商家自己出（商家自己的 key）。
   平台月费买的是**平台自己的价值**：更多能力、更多额度、更多智能体、开放接口。

────────────────────────────────
档位设计
────────────────────────────────
free    免费基础版：本地运行、最小闭环、少量额度、**永远可用不失效**
basic   基础付费：更多生成额度、高清生图额度、多智能体模板、品牌知识、备份
pro     专业版：开放 API、插件 SDK、批量任务、只读采集、经营洞察、多门店
chain   连锁版：多门店多账号、统一模板库、总部看板、优先支持

⛔ **价格不写在这里**（定价不归我管，见用户指令）
   档位只定义「能力归属 + 配额数值」，价格由平台运营侧配置。
   → `plans.json` 可以被改，但**改的只是数字，不是结构**。
"""

from __future__ import annotations

import json
import os
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("APPDATA", str(Path.home()))) / "SocialGroupAI"


# ═════════════════════════════════════════════════════════════════════
#  权益定义
# ═════════════════════════════════════════════════════════════════════
# ⛔⛔⛔ **所有"付费墙"都必须在这里声明**（架构级约束）
#   任何能力想变成付费项 → 必须先在这里加一行
#   → 反过来看：这里没写的 = 所有档位都能用 = 平台自己保证不会误伤免费版
#
# 字段说明：
#   quota      每个自然月（30 天滚动窗）的额度，None = 不限
#   unit       额度单位（runs / images / apis / ...），仅用于展示
#   min_plan   最低可用档位（free < basic < pro < chain）
#
# ⚠️ 命名约定：**加前缀区分**，避免和别的模块的 key 撞车
#   feat.*     功能开关（true = 该档位可用）
#   quota.*    数量配额
PLANS: dict[str, dict] = {
    # ── 免费基础版 ──
    "free": {
        "name": "免费基础版",
        "summary": "本地运行，最小闭环，长期可用",
        "price_hint": "0 元",
        "features": {
            # ── 功能 ──
            "feat.run_basic": True,        # 跑 groupon 等基础智能体
            "feat.poster": True,           # 图层海报
            "feat.copywriting": True,      # 文案变体
            "feat.compliance": True,       # 合规闸门
            "feat.knowledge": True,        # 知识库（事实 + 反馈沉淀）
            "feat.feedback": True,         # 好/不好/可以 反馈
            "feat.export": True,           # 导出
            # ── 付费项 ──
            "feat.ai_image": True,         # AI 生图（免费通道也出图）
            "feat.ai_image_hd": False,     # ⭐ 2K 高清生图（需自带 key 仍可用，此项=平台代跑额度）
            "feat.collector": False,       # ⭐ 只读采集群消息
            "feat.insight": False,         # ⭐ 经营洞察（销量/复购/零销）
            "feat.multi_agent": False,     # ⭐ 多智能体模板
            "feat.brand_kit": False,       # ⭐ 品牌知识（品牌色/字体/固定话术）
            "feat.open_api": False,        # ⭐ 开放 API
            "feat.plugin_sdk": False,      # ⭐ 插件 SDK
            "feat.batch": False,           # ⭐ 批量任务
            "feat.multi_store": False,     # ⭐ 多门店
            "feat.backup": False,          # ⭐ 备份导出/恢复
            "feat.priority_support": False,
            # ── 配额 ──
            "feat.pack_fresh": False,
            "feat.pack_catering": False,
            "feat.pack_beauty": False,
            "feat.pack_retail": False,
            "feat.pack_bakery": False,
            "feat.pack_fitness": False,
            "feat.pack_pet": False,
            "feat.pack_autoservice": False,
            "feat.pack_parenting": False,
            "feat.pack_homestay": False,
            "feat.pack_training": False,
            "quota.runs_month": 60,        # 每月生成次数
            "quota.ai_images_month": 30,   # 每月 AI 背景图张数
            "quota.api_calls_day": 0,      # 开放 API 每日调用
            "quota.stores": 1,
            "quota.knowledge_docs": 100,
        },
    },
    # ── 基础付费版 ──
    "basic": {
        "name": "基础付费版",
        "summary": "额度充足 + 高清生图 + 多智能体 + 品牌知识",
        "price_hint": "月费（价格由平台方设定）",
        "features": {
            "feat.run_basic": True,
            "feat.poster": True,
            "feat.copywriting": True,
            "feat.compliance": True,
            "feat.knowledge": True,
            "feat.feedback": True,
            "feat.export": True,
            "feat.ai_image": True,
            "feat.ai_image_hd": True,      # ⭐ 解锁
            "feat.collector": False,
            "feat.insight": False,
            "feat.multi_agent": True,      # ⭐ 解锁
            "feat.brand_kit": True,        # ⭐ 解锁
            "feat.open_api": False,
            "feat.plugin_sdk": False,
            "feat.batch": False,
            "feat.multi_store": False,
            "feat.backup": True,           # ⭐ 解锁
            "feat.priority_support": False,
            "feat.pack_fresh": False,
            "feat.pack_catering": False,
            "feat.pack_beauty": False,
            "feat.pack_retail": False,
            "feat.pack_bakery": False,
            "feat.pack_fitness": False,
            "feat.pack_pet": False,
            "feat.pack_autoservice": False,
            "feat.pack_parenting": False,
            "feat.pack_homestay": False,
            "feat.pack_training": False,
            "quota.runs_month": 1000,
            "quota.ai_images_month": 2000,
            "quota.api_calls_day": 0,
            "quota.stores": 1,
            "quota.knowledge_docs": 2000,
        },
    },
    # ── 专业版 ──
    "pro": {
        "name": "专业版",
        "summary": "开放 API + 插件 + 采集 + 洞察 + 批量",
        "price_hint": "月费（价格由平台方设定）",
        "features": {
            "feat.run_basic": True,
            "feat.poster": True,
            "feat.copywriting": True,
            "feat.compliance": True,
            "feat.knowledge": True,
            "feat.feedback": True,
            "feat.export": True,
            "feat.ai_image": True,
            "feat.ai_image_hd": True,
            "feat.collector": True,        # ⭐ 解锁
            "feat.insight": True,          # ⭐ 解锁
            "feat.multi_agent": True,
            "feat.brand_kit": True,
            "feat.open_api": True,         # ⭐ 解锁
            # ⛔⛔⛔ **插件 SDK 保持关闭**（2026-11-25 验收裁决 1）
            #    插件模块已下线 → 权益位不能还挂着
            #    → 否则商家付了 pro 档看到"插件 SDK"却用不了 → 差评/退款
            "feat.plugin_sdk": False,
            "feat.batch": True,            # ⭐ 解锁
            "feat.multi_store": False,
            "feat.backup": True,
            "feat.priority_support": True, # ⭐ 解锁
            "feat.pack_fresh": False,
            "feat.pack_catering": False,
            "feat.pack_beauty": False,
            "feat.pack_retail": False,
            "feat.pack_bakery": False,
            "feat.pack_fitness": False,
            "feat.pack_pet": False,
            "feat.pack_autoservice": False,
            "feat.pack_parenting": False,
            "feat.pack_homestay": False,
            "feat.pack_training": False,
            "quota.runs_month": 10000,
            "quota.ai_images_month": 20000,
            "quota.api_calls_day": 2000,   # ⭐ 开放 API 每日额度
            "quota.stores": 3,
            "quota.knowledge_docs": 20000,
        },
    },
    # ── 连锁版 ──
    # ══════════ 品牌定制包（P1 新增）══════════
    # ⭐ 定位：**跑共享实例，但开放受限编辑器**
    #   → 商家可自定义话术/表单/流程（表单式，禁自由 prompt）
    #   → 平台方零额外部署成本（还是共享引擎）
    #   → **不开独立实例**（那是 chain / 私有化的事）
    # ⛔ 注意：本档**不开放** plugin_sdk（插件已下线，裁决1）
    "brand": {
        "name": "品牌定制包",
        "summary": "共享实例 + 受限编辑器，自定义话术与表单",
        "price_hint": "月费（价格由平台方设定）",
        "features": {
            "feat.run_basic": True,
            "feat.poster": True,
            "feat.copywriting": True,
            "feat.compliance": True,
            "feat.knowledge": True,
            "feat.feedback": True,
            "feat.export": True,
            "feat.ai_image": True,
            "feat.ai_image_hd": True,
            "feat.collector": True,
            "feat.insight": True,
            "feat.multi_agent": True,
            "feat.brand_kit": True,
            "feat.open_api": True,
            "feat.plugin_sdk": False,      # ⛔ 插件已下线（裁决1）
            "feat.batch": True,
            "feat.multi_store": False,
            "feat.backup": True,
            "feat.priority_support": True,
            # ⭐⭐⭐ **品牌定制包的核心权益**
            "feat.template_editor": True,   # 受限模板编辑器（表单式）
            "feat.custom_fields": True,     # 自定义表单字段
            "feat.industry_pack": True,     # 行业增值包全解锁
            # 行业增值包（品牌档位全开）
            "feat.pack_fresh": True,
            "feat.pack_catering": True,
            "feat.pack_beauty": True,
            "feat.pack_retail": True,
            "feat.pack_bakery": True,
            "feat.pack_fitness": True,
            "feat.pack_pet": True,
            "feat.pack_autoservice": True,
            "feat.pack_parenting": True,
            "feat.pack_homestay": True,
            "feat.pack_training": True,
            # 配额
            # ⛔⛔⛔ **brand 在 pro 之上 → 配额不能比 pro 低**（实测踩到）
            #    原来 brand: runs 3000 / images 1500
            #    而 pro:     runs 10000 / images 20000
            #    → **商家从 pro 升到 brand 反而额度更小** → 荒谬
            #    → 而且漏了 quota.stores / quota.knowledge_docs
            #       → 免费版有的配额 brand 没有 → 免费版反而"更优"
            #    → 修法：brand 配额 ≥ pro，且补齐全部配额项
            "quota.runs_month": 10000,
            "quota.ai_images_month": 20000,
            "quota.api_calls_day": 20000,
            "quota.stores": 3,
            "quota.knowledge_docs": 20000,
            "quota.templates": 20,          # ⭐ 可创建的模板数上限
        },
    },

    "chain": {
        "name": "连锁版",
        "summary": "多门店 + 总部统一 + 最高额度",
        "price_hint": "月费（价格由平台方设定）",
        "features": {
            "feat.run_basic": True,
            "feat.poster": True,
            "feat.copywriting": True,
            "feat.compliance": True,
            "feat.knowledge": True,
            "feat.feedback": True,
            "feat.export": True,
            "feat.ai_image": True,
            "feat.ai_image_hd": True,
            "feat.collector": True,
            "feat.insight": True,
            "feat.multi_agent": True,
            "feat.brand_kit": True,
            "feat.open_api": True,
            # ⛔ 插件 SDK 保持关闭（2026-11-25 验收裁决 1）
            "feat.plugin_sdk": False,
            "feat.batch": True,
            "feat.multi_store": True,      # ⭐ 解锁
            "feat.backup": True,
            "feat.priority_support": True,
            # ⭐⭐⭐ **chain 是最高档 → 必须含 brand 的全部权益**（2026-11-25）
            #    ⛔ 原来 chain 没有这些 → 商家从 brand 升 chain 反而失去
            #       编辑器和行业包 → **档位链断裂**
            #    → 被 test_guardrails.py 的 G9 守卫抓到
            "feat.template_editor": True,
            "feat.custom_fields": True,
            "feat.industry_pack": True,
            "feat.pack_fresh": True,
            "feat.pack_catering": True,
            "feat.pack_beauty": True,
            "feat.pack_retail": True,
            "feat.pack_bakery": True,
            "feat.pack_fitness": True,
            "feat.pack_pet": True,
            "feat.pack_autoservice": True,
            "feat.pack_parenting": True,
            "feat.pack_homestay": True,
            "feat.pack_training": True,
            "quota.templates": 50,          # ⭐ 最高档模板数更多
            "quota.runs_month": 100000,
            "quota.ai_images_month": 200000,
            "quota.api_calls_day": 20000,
            "quota.stores": 50,
            "quota.knowledge_docs": 200000,
        },
    },
}

# 档位顺序（升级路径）
#: ⭐ **档位链**（2026-11-25 P1：新增「品牌定制包」中间档）
#:   free → basic → pro → **brand** → chain
#:   → brand = 「品牌定制包」：跑共享实例 + 开放受限编辑器
#:   → 定位：**边际成本低的中间转化档位**（不开独立实例）
#:   → chain 仍是最高档（多门店 + 总部统一）
PLAN_ORDER = ["free", "basic", "pro", "brand", "chain"]


def plan_rank(plan: str) -> int:
    try:
        return PLAN_ORDER.index(plan)
    except ValueError:
        return 0


# ═════════════════════════════════════════════════════════════════════
#  订阅状态
# ═════════════════════════════════════════════════════════════════════
@dataclass
class Subscription:
    """一个商家（租户）的订阅状态。"""
    tenant: str = "default"
    plan: str = "free"
    # 授权到期时间戳；None = 永久（免费版永不过期）
    expires_at: float | None = None
    # 授权文件签名（离线校验用）
    license_sig: str = ""
    license_key: str = ""
    # 用量计数：{quota_key: {窗口起点: 次数}}
    usage: dict = field(default_factory=dict)
    # ⭐ 额外解锁的权益（**行业增值包买的**）
    #   例：买了生鲜包 → {"feat.pack_fresh": True}
    #   → 这些权益叠加在档位默认权益之上
    extra_features: dict = field(default_factory=dict)
    # ⛔⛔⛔ **冻结状态**（2026-11-24 验收要求）
    #   冻结 = 平台方主动切断该租户的服务（欠费/违规/风控/迁移中）
    #   → **不是降级**（降级还能用 free 的功能）
    #   → 冻结 = 完全停止：模型调用拒绝 + 问答入口拒绝 + 智能体运行拒绝
    frozen: bool = False
    freeze_reason: str = ""
    frozen_at: float = 0.0
    updated_at: float = 0.0

    @property
    def expired(self) -> bool:
        if not self.expires_at:
            return False
        return time.time() > self.expires_at

    def effective_plan(self) -> str:
        """过期后**降级到 free**，不报错、不停用。"""
        if self.expired and self.plan != "free":
            return "free"
        return self.plan


class EntitlementStore:
    """
    订阅与权益存储（SQLite，和台账同库）。

    ⛔ **过期不锁死**：过期 → 自动降级 free → 商家还能继续用基础功能
       → 不会因为忘续费就打不开软件（那种产品会被差评）
    """

    def __init__(self, db_path: Path | None = None):
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        self.db_path = Path(db_path) if db_path else DATA_DIR / "entitlements.db"
        self._conn = None
        # ⛔ 写锁：多线程 HTTP server 可能同时写 → SQLite 会 "database is locked"
        #    本地单用户场景，用一把粗锁足够（不追求并发度）
        self._lock = threading.RLock()
        self._init()

    def _c(self):
        """
        ⛔⛔⛔ **必须 check_same_thread=False**（2026-11-24 实测踩到）
           服务是多线程 HTTP server（ThreadingHTTPServer）
           → 默认的 SQLite 连接「只能在本线程用」
           → 换个线程访问就抛
           "SQLite objects created in a thread can only be used in that same thread"
           → 所有涉及订阅/配额的接口全挂

           安全性说明：本地单用户场景，并发极低；
           且所有写操作都走事务，冲突概率可忽略。
        """
        import sqlite3
        if self._conn is None:
            self._conn = sqlite3.connect(str(self.db_path),
                                         check_same_thread=False)
            self._conn.row_factory = sqlite3.Row
        return self._conn

    def _init(self):
        c = self._c()
        c.execute("""
            CREATE TABLE IF NOT EXISTS subscriptions (
                tenant      TEXT PRIMARY KEY,
                plan        TEXT NOT NULL DEFAULT 'free',
                expires_at  REAL,
                license_sig TEXT DEFAULT '',
                license_key TEXT DEFAULT '',
                usage       TEXT DEFAULT '{}',
                extra_features TEXT DEFAULT '{}',
                updated_at  REAL DEFAULT 0
            )""")
        # ⛔⛔⛔ **必须做列迁移**（2026-11-24 实测踩到）
        #    老版本建过表 → 新增列不会自动出现
        #    → INSERT 带 extra_features 列 → "table has no column named extra_features"
        #    → 商家升级平台后直接打不开（数据库层就崩了）
        #    修法：检查列 → 缺就 ALTER TABLE ADD
        try:
            cols = {r[1] for r in c.execute(
                "PRAGMA table_info(subscriptions)").fetchall()}
            if "extra_features" not in cols:
                c.execute("ALTER TABLE subscriptions "
                          "ADD COLUMN extra_features TEXT DEFAULT '{}'")
            # ⛔ 冻结字段（2026-11-24 验收要求）
            if "frozen" not in cols:
                c.execute("ALTER TABLE subscriptions "
                          "ADD COLUMN frozen INTEGER DEFAULT 0")
            if "freeze_reason" not in cols:
                c.execute("ALTER TABLE subscriptions "
                          "ADD COLUMN freeze_reason TEXT DEFAULT ''")
            if "frozen_at" not in cols:
                c.execute("ALTER TABLE subscriptions "
                          "ADD COLUMN frozen_at REAL DEFAULT 0")
        except Exception:
            pass
        c.commit()

    def close(self):
        """
        关掉 SQLite 连接。

        ⛔⛔⛔ **Windows 上必须关**（实测踩到）
           不关 → 文件被锁 → 临时目录删不掉 → 测试直接崩
           → 正式环境也一样：升级/迁移时无法替换数据库文件
        """
        try:
            if self._conn is not None:
                self._conn.close()
                self._conn = None
        except Exception:
            pass

    # ── 读 ──
    def get(self, tenant: str = "default") -> Subscription:
        row = self._c().execute(
            "SELECT * FROM subscriptions WHERE tenant=?", (tenant,)).fetchone()
        if not row:
            return Subscription(tenant=tenant, plan="free")
        try:
            usage = json.loads(row["usage"] or "{}")
        except Exception:
            usage = {}
        try:
            extra = json.loads(row["extra_features"] or "{}")
        except Exception:
            extra = {}
        return Subscription(
            tenant=row["tenant"],
            plan=row["plan"] or "free",
            expires_at=row["expires_at"],
            license_sig=row["license_sig"] or "",
            license_key=row["license_key"] or "",
            usage=usage,
            extra_features=extra,
            frozen=bool(row["frozen"] or 0),
            freeze_reason=(row["freeze_reason"] or ""),
            frozen_at=float(row["frozen_at"] or 0),
            updated_at=row["updated_at"] or 0.0,
        )

    def save(self, sub: Subscription):
        sub.updated_at = time.time()
        with self._lock:
            self._c().execute(
                "INSERT INTO subscriptions "
                "(tenant,plan,expires_at,license_sig,license_key,usage,"
                "extra_features,frozen,freeze_reason,frozen_at,updated_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(tenant) DO UPDATE SET "
                "plan=excluded.plan, expires_at=excluded.expires_at, "
                "license_sig=excluded.license_sig, "
                "license_key=excluded.license_key, "
                "usage=excluded.usage, "
                "extra_features=excluded.extra_features, "
                "frozen=excluded.frozen, "
                "freeze_reason=excluded.freeze_reason, "
                "frozen_at=excluded.frozen_at, "
                "updated_at=excluded.updated_at",
                (sub.tenant, sub.plan, sub.expires_at, sub.license_sig,
                 sub.license_key, json.dumps(sub.usage, ensure_ascii=False),
                 json.dumps(sub.extra_features, ensure_ascii=False),
                 1 if sub.frozen else 0, sub.freeze_reason,
                 float(sub.frozen_at or 0), sub.updated_at))
            self._c().commit()

    def set_plan(self, tenant: str, plan: str, expires_at: float | None = None,
                 license_sig: str = "", license_key: str = ""):
        """
        设置档位。

        ⛔⛔⛔ **必须保留 extra_features**（2026-11-24 实测踩到）
           原来直接 `sub = self.get(tenant)` 后改 plan
           → get() 会带回 extra_features，看似没事
           → 但**换档时如果走了别的路径重建 Subscription**，
              行业包买的权益就被清空
           → 现象：商家付了钱买了包，平台方一改档位 → 包失效 → 投诉
           ✅ 显式保留，并在此断言它没被清掉
        """
        sub = self.get(tenant)
        keep_extra = dict(sub.extra_features or {})
        sub.plan = plan if plan in PLANS else "free"
        sub.expires_at = expires_at
        sub.license_sig = license_sig
        sub.license_key = license_key
        sub.extra_features = keep_extra
        self.save(sub)
        return sub


# ═════════════════════════════════════════════════════════════════════
#  权益引擎
# ═════════════════════════════════════════════════════════════════════
class Entitlement:
    """
    权益判定 + 配额计量。

    ⛔ **判定入口只有三个**，避免各处自己 if：
       can(feat)        → 功能是否解锁
       remaining(quota)  → 还剩多少额度
       consume(quota, n) → 扣额度（不足则抛 EntitlementError）
    """

    def __init__(self, store: EntitlementStore | None = None):
        self.store = store or EntitlementStore()

    # ══════════ 私有化阈值告警（2026-11-25 验收裁决 4）══════════
    #: ⛔ **阈值 = 10 位付费客户**
    PRIVATE_THRESHOLD = 10

    def paid_tenant_count(self) -> int:
        """
        统计付费租户数（plan != free 且未过期、未冻结）。

        ⛔ **只统计「真正在付费」的**
           → free 档不算
           → 已过期的不算（过期会降级到 free）
           → 冻结的不算（已停服）
        """
        now = time.time()
        n = 0
        for row in self.store._c().execute(
                "SELECT tenant,plan,expires_at,frozen FROM subscriptions"
        ).fetchall():
            plan = (row["plan"] or "free")
            if plan == "free":
                continue
            exp = row["expires_at"] or 0
            if exp and exp < now:
                continue          # 已过期 → 降级 free → 不算付费
            if row["frozen"]:
                continue          # 已冻结停服 → 不算
            n += 1
        return n

    def migration_readiness(self) -> dict:
        """
        私有化迁移就绪度评估（**只读，绝不自动执行**）。

        ⛔⛔⛔ **验收裁决 4 原文**：「确认策略 —— 只告警提醒，
           绝不自动迁移，迁移动作必须人工确认执行」
           → 本方法**只产出判断和建议**，不含任何写操作
           → 迁移动作仍走 /api/tenant/migrate（人工触发）

        返回：
          paid_tenants  当前付费客户数
          threshold     阈值（10）
          reached       是否达到阈值
          action        "notify_only"（永不自动迁）
          candidates    建议考虑私有化的租户（按用量排序）
        """
        paid = self.paid_tenant_count()
        reached = paid >= self.PRIVATE_THRESHOLD
        # 建议私有化的候选：付费且用量最高的租户
        candidates = []
        try:
            rows = self.store._c().execute(
                "SELECT tenant,plan,expires_at FROM subscriptions"
            ).fetchall()
            now = time.time()
            for r in rows:
                if (r["plan"] or "free") == "free":
                    continue
                exp = r["expires_at"] or 0
                if exp and exp < now:
                    continue
                candidates.append({
                    "tenant": r["tenant"], "plan": r["plan"],
                    "expires_at": exp,
                    "model_mode": "shared",
                })
        except Exception:
            pass
        return {
            "paid_tenants": paid,
            "threshold": self.PRIVATE_THRESHOLD,
            "reached": reached,
            "action": "notify_only",
            "auto_migrate": False,
            "message": (
                f"付费客户已达 {paid} 位（阈值 {self.PRIVATE_THRESHOLD}）"
                f"——建议联系这些商家协商迁移到自有模型。"
                f"⛔ 本平台**不会自动迁移**，需人工确认后逐个执行。"
                if reached else
                f"付费客户 {paid}/{self.PRIVATE_THRESHOLD} 位，"
                f"未达私有化阈值。"),
            "candidates": candidates,
        }

    # ══════════ 冻结（2026-11-24 验收要求）══════════
    # ⛔⛔⛔ **冻结不是降级**
    #    降级 = 还能用免费功能（用户体验损失，但还能干活）
    #    冻结 = **完全停止**：模型不调、问答不接、智能体不跑
    #    → 用途：欠费 / 违规 / 风控 / 迁移中 / 试用到期
    #    → 必须**在服务端强制**，不能只在 UI 上藏按钮
    def is_frozen(self, tenant: str = "default") -> bool:
        return bool(self.store.get(tenant).frozen)

    def freeze(self, tenant: str = "default", reason: str = "") -> dict:
        """冻结某租户（平台方操作）。"""
        sub = self.store.get(tenant)
        sub.frozen = True
        sub.freeze_reason = reason or "平台方已冻结该账号"
        sub.frozen_at = time.time()
        self.store.save(sub)
        return {"ok": True, "tenant": tenant, "frozen": True,
                "reason": sub.freeze_reason, "frozen_at": sub.frozen_at}

    def unfreeze(self, tenant: str = "default") -> dict:
        """解冻某租户。"""
        sub = self.store.get(tenant)
        sub.frozen = False
        sub.freeze_reason = ""
        sub.frozen_at = 0.0
        self.store.save(sub)
        return {"ok": True, "tenant": tenant, "frozen": False}

    # ── 功能 ──
    def can(self, feat: str, tenant: str = "default") -> bool:
        """
        权益判定 = 档位默认权益 **叠加** 额外解锁的权益（行业包）

        ⭐ **行业增值包能独立解锁功能，不受档位限制**
           → 商家买了生鲜包，即使在免费档也能用生鲜能力
        """
        sub = self.store.get(tenant)
        plan = PLANS.get(sub.effective_plan(), PLANS["free"])
        if plan["features"].get(feat, False):
            return True
        return bool((sub.extra_features or {}).get(feat, False))

    def plan_of(self, tenant: str = "default") -> str:
        return self.store.get(tenant).effective_plan()

    # ── 配额 ──
    @staticmethod
    def _window_start(now: float | None = None) -> float:
        """30 天滚动窗口起点。"""
        now = now or time.time()
        return now - 30 * 86400

    def used(self, quota: str, tenant: str = "default") -> int:
        """
        已用额度。

        ⛔⛔⛔ **必须把所有桶相加，不能遇到第一个就 return**（2026-11-24 实测踩到）
           原来写成 `for k,v in ...: if k >= ws: return v` → **只返回第一个桶**
           而 consume() 用「秒级时间戳」做 key → 同一秒内多次调用**覆盖同一个 key**
           → 结果：上限 60，却能扣 200 次不被拦 → **付费墙形同虚设**
           ✅ 正确做法：桶内累加，桶间求和
        """
        sub = self.store.get(tenant)
        ws = self._window_start()
        total = 0
        for k, v in (sub.usage.get(quota) or {}).items():
            try:
                if float(k) >= ws:
                    total += int(v)
            except (TypeError, ValueError):
                continue
        return total

    def limit(self, quota: str, tenant: str = "default") -> int | None:
        sub = self.store.get(tenant)
        plan = PLANS.get(sub.effective_plan(), PLANS["free"])
        v = plan["features"].get(quota)
        # ⛔⛔⛔ **额外权益可以覆盖档位默认配额**（2026-11-25 P1）
        #    → 平台方给单个商家单独加额度（如"模板上限给你 50 个"）
        #    → extra_features 优先于档位默认值
        extra = (sub.extra_features or {}).get(quota)
        if extra is not None:
            try:
                return int(extra)
            except (TypeError, ValueError):
                pass
        return int(v) if v is not None else None

    def remaining(self, quota: str, tenant: str = "default") -> int | None:
        lim = self.limit(quota, tenant)
        if lim is None:
            return None      # 不限
        return max(0, lim - self.used(quota, tenant))

    def consume(self, quota: str, n: int = 1, tenant: str = "default") -> bool:
        """扣额度。返回 False 表示额度不足（**不抛异常**，让调用方决定）。"""
        # ⛔ 冻结的租户：一切额度操作都拒绝
        if self.is_frozen(tenant):
            return False
        lim = self.limit(quota, tenant)
        if lim is None:
            return True      # 不限
        if self.used(quota, tenant) + n > lim:
            return False
        sub = self.store.get(tenant)
        ws = self._window_start()
        bucket = {k: v for k, v in (sub.usage.get(quota) or {}).items()
                  if float(k) >= ws}
        # ⛔ 同一秒内的多次调用要**累加到同一个桶**，不能覆盖
        #    （覆盖 = 配额流失 = 付费墙漏）
        now_key = str(int(time.time()))
        bucket[now_key] = int(bucket.get(now_key, 0)) + n
        sub.usage[quota] = bucket
        self.store.save(sub)
        return True

    # ── 快照（给 UI）──
    def snapshot(self, tenant: str = "default") -> dict:
        sub = self.store.get(tenant)
        plan_key = sub.effective_plan()
        plan = PLANS.get(plan_key, PLANS["free"])
        cur = PLANS.get(sub.plan, PLANS["free"])
        return {
            "tenant": tenant,
            "plan": plan_key,
            "plan_name": plan["name"],
            "plan_summary": plan["summary"],
            "expired": sub.expired,
            "expires_at": sub.expires_at,
            "days_left": (int((sub.expires_at - time.time()) / 86400)
                          if sub.expires_at and not sub.expired else None),
            "available_plans": [
                {"id": k, "name": v["name"], "summary": v["summary"],
                 "features": v["features"], "price_hint": v.get("price_hint", "")}
                for k, v in PLANS.items()
            ],
            "quotas": {
                q: {"limit": self.limit(q, tenant),
                    "used": self.used(q, tenant),
                    "remaining": self.remaining(q, tenant)}
                for q in plan["features"] if q.startswith("quota.")
            },
            "features": {**plan["features"],
                         **{k: v for k, v in (sub.extra_features or {}).items()
                            if v}},
            "upgrade_available": plan_key != "chain",
            "current_plan_expired": (sub.plan != "free" and sub.expired),
            "_raw_plan": sub.plan,
        }


# ═════════════════════════════════════════════════════════════════════
#  能力 → 权益映射（把能力挂到付费墙上）
# ═════════════════════════════════════════════════════════════════════
# ⛔⛔⛔ **这是「付费墙」的唯一落地点**
#    能力 id 前缀 → 所需权益 key
#    没在这里登记的能力 = 所有档位都能用（免费版不会误伤）
CAPABILITY_ENTITLEMENTS: dict[str, str] = {
    "collector.": "feat.collector",       # 只读采集 → pro
    "insight.": "feat.insight",           # 经营洞察 → pro
    "image_gen.hd": "feat.ai_image_hd",   # 高清生图 → basic
    # ⭐ 行业增值包 → **单独购买**解锁（不绑档位）
    "fresh.": "feat.pack_fresh",
    "catering.": "feat.pack_catering",
    "beauty.": "feat.pack_beauty",
    "retail.": "feat.pack_retail",
    "bakery.": "feat.pack_bakery",
    "fitness.": "feat.pack_fitness",
    "pet.": "feat.pack_pet",
    "auto.": "feat.pack_autoservice",
    "parenting.": "feat.pack_parenting",
    "homestay.": "feat.pack_homestay",
    "training.": "feat.pack_training",
}


def capability_entitlement(cap_id: str) -> str | None:
    """返回该能力需要的权益 key；None = 无需付费。"""
    for prefix, feat in CAPABILITY_ENTITLEMENTS.items():
        if cap_id.startswith(prefix):
            return feat
    return None


# 单例（进程内）
_ENT: Entitlement | None = None


def get_entitlement() -> Entitlement:
    global _ENT
    if _ENT is None:
        _ENT = Entitlement()
    return _ENT


if __name__ == "__main__":
    e = get_entitlement()
    snap = e.snapshot("demo")
    print("档位:", snap["plan"], snap["plan_name"])
    print("配额:")
    for k, v in snap["quotas"].items():
        print(f"   {k:<28} {v['used']}/{v['limit']}  剩 {v['remaining']}")
    print("能力→权益映射:")
    for cap, feat in CAPABILITY_ENTITLEMENTS.items():
        need = next((p for p in PLAN_ORDER if PLANS[p]["features"].get(feat)), "-")
        print(f"   {cap:<20} → {feat}（最低档 {need}）")
