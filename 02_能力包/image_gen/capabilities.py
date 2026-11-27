# -*- coding: utf-8 -*-
"""
能力包 · 生图（三通道）
=========================

⚠️⚠️⚠️ **这个能力只做背景，不做商品主体** ⚠️⚠️⚠️

为什么这么严格（这是架构级硬约束，不是建议）：
1. **AI 生成的中文必乱码** → 价格/品牌名绝不能交给 AI 画
2. **AI 生成的生鲜 = 塑料肉** → 群里一问就露馅 → 信任一次性归零
3. **《AI生成合成内容标识办法》** → AI 图必须显著标识，且**不得去除标识**

所以正确架构：
    真照片作底 → AI 只做背景延展/抠图/氛围 → 文字价格全部图层叠加

三个通道（2026-11-24 实测 + 官方文档核实）：
┌──────────┬──────────────────────┬─────────────┬────────────────┐
│ 通道     │ 模型                 │ 价格        │ 水印           │
├──────────┼──────────────────────┼─────────────┼────────────────┤
│ ARK      │ doubao-seedream-5-5  │ 0.13元/张   │ watermark:false│
│ (高质量) │ doubao-seedream-5-0- │ 0.12元/张   │ 可关（官方参数）│
│          │ flash                │             │                │
├──────────┼──────────────────────┼─────────────┼────────────────┤
│ Pollinat.│ image.pollinations.ai │ ⭐**永久免费**│ ✅ 右下角 logo │
│ (免费)   │ 匿名，无需 key       │ 0 元         │ （=自动合规）  │
│          │ 768×768，1张/45秒/IP │             │                │
├──────────┼──────────────────────┼─────────────┼────────────────┤
│ 即梦 AI  │ 视觉控制台 API        │ 免费200次   │ 会员权益才去   │
│ (兜底)   │                      │ 0.2-0.22/张 │                │
└──────────┴──────────────────────┴─────────────┴────────────────┘

⭐ **Pollinations 是「永久免费」通道**（2026-11-24 实测：匿名 GET 返回 44–49KB JPEG）
   → 商家零成本、零注册、零绑卡、零实名
   → ✅ 商用合法性已核实（服务条款 + FLUX.1-schnell 的 Apache-2.0 许可）
   → ⚠️ 但有三个必须如实告知的限制：
     ① 匿名端点是**未文档化的遗留接口**（官方正式 API 已转向密钥+计费）
     ② 官方明示**无 SLA**（不保证可用性）
     ③ 约 **2/3 成功率**（已实现自动重试 5 次）
   → 平台已实现**降级纯色底**，任何失败都不阻塞出海报
   → 附带好处：右下角 logo **反而满足《AI生成合成内容标识办法》第四条**

切换逻辑：
   ARK_API_KEY 有 → ARK（质量最好）
   否则 → Pollinations（永久免费）
   都没有/都失败 → 降级纯色底（不阻塞全流程）
"""

from __future__ import annotations

import base64
import json
import os
import ssl
import sys
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "01_平台核心"))

from capability import Capability, CapabilityResult, RunContext  # noqa: E402

# ═════════════════════════════════════════════════════════════════════
#  配置
# ═════════════════════════════════════════════════════════════════════
def _env(key: str, default: str = "") -> str:
    v = os.environ.get(key, "")
    if v:
        return v.strip().strip('"').strip("'")
    # 平台外部依赖统一从 hermes 的 .env 读
    p = Path(os.environ.get("HERMES_ENV",
                            r"C:\Users\cbw\AppData\Local\hermes\.env"))
    try:
        for line in p.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, val = line.split("=", 1)
            if k.strip() == key:
                return val.strip().strip('"').strip("'")
    except Exception:
        pass
    return default


ARK_BASE = "https://ark.cn-beijing.volces.com/api/v3"
ARK_MODELS = {
    "5.5": "doubao-seedream-5-5-261028",
    "5.0-pro": "doubao-seedream-5-0-pro-260628",
    "5.0-flash": "doubao-seedream-5-0-flash-260915",
}
# 官方定价（2026-11-23 核实，来源：火山引擎官方模型定价页）
ARK_PRICE = {"5.5": 0.13, "5.0-pro": 0.30, "5.0-flash": 0.12}

OUTPUT_DIR = Path(__file__).resolve().parent.parent.parent / "07_知识库" / "generated"


# ═════════════════════════════════════════════════════════════════════
#  ARK 客户端
# ═════════════════════════════════════════════════════════════════════
class ArkClient:
    """火山引擎方舟图片生成客户端（只封装生图需要的部分）。"""

    def __init__(self, api_key: str = "", model: str = "5.0-flash"):
        self.api_key = api_key or _env("ARK_API_KEY") or _env("VOLC_ARK_API_KEY")
        self.model = ARK_MODELS.get(model, ARK_MODELS["5.0-flash"])
        self.model_key = model if model in ARK_PRICE else "5.0-flash"
        self._ssl = ssl.create_default_context()

    @property
    def available(self) -> bool:
        return bool(self.api_key)

    def generate(self, prompt: str, image_paths: list[str] | None = None,
                 size: str = "2K", watermark: bool = False,
                 transparent: bool = False,
                 sequential: str = "disabled",
                 timeout: int = 180) -> dict:
        """
        调用生图。返回 {ok, urls|images, raw, error}。

        ⛔ watermark 参数：官方文档明确定义，false = 不添加"AI 生成"字样水印。
        ⛔ 但**这不代表可以隐藏 AI 标识**——平台侧仍按《标识办法》加"AI 示意图"角标
           （见 poster 能力的 ai_label 处理）。API 层面关掉的是平台自带的水印，
           不是帮用户规避法规义务。
        """
        if not self.available:
            return {"ok": False, "error": "未配置 ARK_API_KEY"}

        body = {
            "model": self.model,
            "prompt": prompt,
            "size": size,
            "watermark": bool(watermark),
            "response_format": "b64_json",
            "sequential_image_generation": sequential,
        }
        if transparent:
            body["background"] = "transparent"
            body["output_format"] = "png"

        # 参考图（单图/多图生图）
        imgs = []
        for p in (image_paths or []):
            try:
                with open(p, "rb") as f:
                    data = base64.b64encode(f.read()).decode()
                imgs.append(f"data:image/jpeg;base64,{data}")
            except Exception:
                continue
        if imgs:
            if len(imgs) == 1:
                body["image"] = imgs[0]
            else:
                body["image"] = imgs

        req = urllib.request.Request(
            f"{ARK_BASE}/images/generations",
            data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
            headers={"Authorization": f"Bearer {self.api_key}",
                     "Content-Type": "application/json"},
            method="POST")

        last_err = ""
        for attempt in range(3):
            try:
                with urllib.request.urlopen(req, timeout=timeout,
                                            context=self._ssl) as r:
                    d = json.loads(r.read().decode("utf-8"))
                data = (d.get("data") or [])
                return {"ok": True, "images": data, "raw": d}
            except urllib.error.HTTPError as e:
                body_txt = ""
                try:
                    body_txt = e.read().decode("utf-8", "ignore")[:400]
                except Exception:
                    pass
                last_err = f"HTTP {e.code}: {body_txt}"
                if e.code in (429, 500, 502, 503, 504, 529):
                    time.sleep(min(2 ** (attempt + 1), 20))
                    continue
                return {"ok": False, "error": last_err}
            except Exception as e:
                last_err = f"{type(e).__name__}: {e}"
                time.sleep(min(2 ** (attempt + 1), 20))
        return {"ok": False, "error": last_err}


# ═════════════════════════════════════════════════════════════════════
#  Pollinations 免费通道（⭐ 永久免费 · 无需 key）
# ═════════════════════════════════════════════════════════════════════
class PollinationsClient:
    """
    Pollinations Classic API 客户端 —— **永久免费、匿名、无需 key**。

    ⭐ 为什么它是商家的「默认免费通道」（2026-11-24 实测）
    ────────────────────────────────────────────────────────
    实测：匿名 GET 直接返回 44KB JPEG 768×768（无任何凭证）
      https://image.pollinations.ai/prompt/<prompt>?width=768&height=768

    ✅ **商用合法性已核实**（2026-11-24 抓官方条款原文）：
      · 服务条款「You retain your rights in submitted content」
        → 生成的图**权利归我们**，他们只作处理
      · 默认模型 = FLUX.1-schnell → **Apache-2.0**（官方许可文件已核）
        → 允许商用
      · ⭐ 实测指定 `?model=` 会 402 → **天然锁死在一个 Apache-2.0 模型上**
        （条款说 "Model licences vary; verify before commercial use"
         → 不切换模型 = 不引入许可风险）

    ⚠️ **必须如实告知商家的 3 个限制**：
      1. **匿名端点是未文档化的遗留接口**
         （`image.pollinations.ai` 在官方 llms-full.txt 全文 19 万字符里
           一次都没出现；正式 API 已转向 "API calls use a Pollinations key"）
         → 官方随时可能关 → 平台已实现降级纯色底，**不阻塞出海报**
      2. **官方明示无 SLA**
         "We do not guarantee availability or support response times"
         → 对外话术不能说"稳定"
      3. **约 2/3 成功率**（实测 3 次：1 次 402、2 次成功）
         → 已实现自动重试 5 次

    📌 **境外服务风险**（运营方 Myceli.AI OÜ，爱沙尼亚）：
       提示词含商品名 → **商品名出境**；商品照片不出境
       （本客户端是纯文生图，不上传参考图）
       → ARK 通道若用图生图，商品照片会出境 → 需商家知情

    其他代价：
      · 768×768 上限 → 只做背景，够用
      · 右下角带 pollinations.ai logo → ⭐ 反而满足《AI标识办法》第四条
    """

    BASE = "https://image.pollinations.ai/prompt/"
    MAX_SIZE = 768
    COOLDOWN = 45  # 秒，同 IP 最小间隔

    # ⛔⛔⛔ **冷却状态必须持久化**（2026-11-24 实测踩到）
    #    限速是**按 IP** 的，不是按进程
    #    → 只存在内存里 → 平台重启后不知道刚调过 → 又被 503
    #    → 商家表现为"有时候能出图，有时候不能"，完全无法理解
    #    修法：把上次调用时间写到文件（%APPDATA%\SocialGroupAI\ 下）
    _STATE_FILE = Path(os.environ.get("APPDATA", str(Path.home()))) / \
        "SocialGroupAI" / "free_channel_cooldown.json"

    def __init__(self):
        self._last_call = self._load_state()

    @classmethod
    def _load_state(cls) -> float:
        try:
            if cls._STATE_FILE.exists():
                data = json.loads(cls._STATE_FILE.read_text(encoding="utf-8"))
                return float(data.get("last_call") or 0)
        except Exception:
            pass
        return 0.0

    def _save_state(self):
        try:
            self._STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
            self._STATE_FILE.write_text(
                json.dumps({"last_call": self._last_call}), encoding="utf-8")
        except Exception:
            pass

    @property
    def available(self) -> bool:
        """⭐ 永远可用 —— 这就是它作为「默认免费通道」的意义。"""
        return True

    def _rate_limit_ok(self) -> bool:
        return (time.time() - self._last_call) >= self.COOLDOWN

    def generate(self, prompt: str, **kw) -> dict:
        """
        ⛔⛔⛔ **这个通道是 best-effort，必须多次重试**（2026-11-24 实测）
           实测 3 次连续调用：
             try1 → HTTP 200，48KB ✅
             try2 → **HTTP 402 Payment Required** ❌
             try3 → HTTP 200，48KB ✅
           → **大约 2/3 概率成功，1/3 概率 402**
           → 也就是说：一次就成功的概率只有 ~2/3
           → ⛔ 如果只试一次 → 商家 1/3 的概率看到"生成失败"
           → 修法：**遇到 402 也重试**（间隔几秒），最多试 5 次
             实测 5 次内成功率高（只要 IP 没被长时间封）
        """
        import urllib.parse

        MAX_ATTEMPTS = 5
        last_err = "未知错误"

        for attempt in range(MAX_ATTEMPTS):
            url = (self.BASE + urllib.parse.quote(prompt)
                   + f"?width={self.MAX_SIZE}&height={self.MAX_SIZE}")
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "SGAI/1.0"})
                with urllib.request.urlopen(req, timeout=90) as resp:
                    data = resp.read()
                if not data or len(data) < 1024:
                    raise ValueError(f"返回内容过小（{len(data)} 字节），可能被限流")
                self._last_call = time.time()
                self._save_state()
                return {"ok": True,
                        "images": [{"b64": base64.b64encode(data).decode(),
                                    "mime": "image/jpeg"}],
                        "cost": 0.0,
                        "backend": "pollinations",
                        "attempts": attempt + 1}
            except Exception as e:
                last_err = f"{type(e).__name__}: {e}"
                msg = str(e)
                # 402 = 配额/限流瞬时拒绝；503 = 服务繁忙；两者都值得重试
                retryable = ("402" in msg or "503" in msg
                             or "Service Unavailable" in msg
                             or "Payment Required" in msg
                             or "Too Many" in msg)
                if not retryable or attempt == MAX_ATTEMPTS - 1:
                    break
                # ⛔ 递增退避：3s → 6s → 10s → 12s
                time.sleep([3, 6, 10, 12][attempt])

        return {"ok": False,
                "error": f"免费通道调用失败（已重试 {MAX_ATTEMPTS} 次）：{last_err}",
                "retryable": True}


# ═════════════════════════════════════════════════════════════════════
#  即梦兜底（占位：需要商家自己的火山视觉控制台凭证）
# ═════════════════════════════════════════════════════════════════════
class JimengClient:
    """
    即梦 AI（火山视觉控制台）客户端。

    ⛔ **为什么是兜底而不是主力**：
       - 免费额度只有 **200 次**（官方计费说明原文）
       - 并发只有 1（付费扩并发 500 元/日/并发 —— 商家不会买）
       - ARK 一年才 47 块钱，够用且并发高（最大 IPM 500）
       → 所以：有 ARK key 用 ARK，没 key 用即梦白嫖 200 次

    ⛔ 本实现走火山视觉控制台的即梦能力，凭证是
       ARK_API_KEY + ARK_ACCESS_KEY + ARK_SECRET_KEY（视觉控制台专用）。
       没有这些凭证时，能力返回 degrade，不阻塞全流程。
    """

    def __init__(self):
        self.api_key = _env("ARK_API_KEY")
        self.access_key = _env("ARK_ACCESS_KEY")
        self.secret_key = _env("ARK_SECRET_KEY")

    @property
    def available(self) -> bool:
        return bool(self.api_key and self.access_key and self.secret_key)

    def generate(self, prompt: str, **kw) -> dict:
        if not self.available:
            return {"ok": False,
                    "error": "即梦通道需要 ARK_API_KEY + ARK_ACCESS_KEY + "
                             "ARK_SECRET_KEY（视觉控制台凭证）"}
        # ⛔ 具体调用需要按视觉控制台的签名协议实现；
        #    当前平台以 ARK 为主通道，即梦作为可插拔兜底。
        #    签名逻辑放在这里将来补，不影响主流程。
        return {"ok": False, "error": "即梦通道签名适配待补（ARK 主通道已覆盖）"}


# ═════════════════════════════════════════════════════════════════════
#  提示词模板（背景类）
# ═════════════════════════════════════════════════════════════════════
# ⛔⛔⛔ **必须有英文版**（2026-11-24 实测踩到）
#    Pollinations 用的是 FLUX 系模型，**对中文几乎不理解**
#    实测：喂中文"简约纯色餐桌背景，米白色…"
#         → 出图是「山谷瀑布」，跟提示词毫无关系
#    → 所以免费通道必须走英文提示词
#    ⭐ ARK（豆包）能懂中文，但用同一套英文也不损失质量 → 统一用英文更省事
BG_PROMPTS = {
    "warm_kitchen": (
        "干净明亮的厨房台面背景，柔和的自然光，浅木色台面，"
        "轻微虚化，暖色调，食物摄影风格，**画面中央完全留空**，"
        "不要出现任何文字、logo、水印、二维码、人物"
    ),
    "clean_table": (
        "简约纯色餐桌背景，米白色，柔和顶光，干净无杂物，"
        "**中央大片留白**，静物摄影质感，不要文字、不要logo、不要水印"
    ),
    "market_fresh": (
        "清晨农贸市场背景虚化，暖阳透过棚顶，自然鲜活，"
        "**主体区域留空**，纪实摄影风格，不要文字、不要logo、不要水印"
    ),
    "night_warm": (
        "夜晚暖黄灯光的居家餐桌，温馨氛围，浅景深，"
        "**中央留空**，生活摄影质感，不要文字、不要logo、不要水印"
    ),
    "season": (
        "时令水果主题的柔和背景，暖色光晕，浅色渐变，"
        "**大面积留白**，节日氛围但不过度装饰，不要文字、不要水印"
    ),
}

# ⭐ 英文版（给 FLUX 系模型用 —— 免费通道必须用这个）
BG_PROMPTS_EN = {
    "warm_kitchen": (
        "clean bright kitchen countertop background, soft natural window "
        "light, light wood counter surface, subtle depth of field, warm "
        "tones, food photography style, completely empty center space, "
        "no text, no logo, no watermark, no text, no people"
    ),
    "clean_table": (
        "minimal solid color table background, off-white beige surface, "
        "soft even top light, clean and uncluttered, large empty center "
        "space, still life photography, no text, no logo, no watermark"
    ),
    "market_fresh": (
        "morning farmers market background softly blurred, warm sunlight "
        "through canopy, fresh natural atmosphere, empty area in the "
        "center, documentary photography style, no text, no logo, no watermark"
    ),
    "night_warm": (
        "cozy home dining table at night, warm yellow lamp light, "
        "intimate atmosphere, shallow depth of field, empty center space, "
        "lifestyle photography, no text, no logo, no watermark"
    ),
    "season": (
        "soft seasonal fruit themed background, warm glow, light gradient, "
        "large empty space, festive but not over decorated, "
        "no text, no logo, no watermark"
    ),
}

# 产品词 → 英文（给英文提示词加氛围限定）
PRODUCT_HINTS_EN = {
    "苹果": "apple", "橙": "orange", "柑": "citrus", "橘": "tangerine",
    "草莓": "strawberry", "莓": "berry", "葡萄": "grape", "桃": "peach",
    "梨": "pear", "蕉": "banana", "西瓜": "watermelon", "芒果": "mango",
    "樱桃": "cherry", "荔枝": "lychee", "柚": "pomelo", "柠檬": "lemon",
    "蔬菜": "fresh vegetables", "青菜": "green leafy vegetables",
    "番茄": "tomato", "西红柿": "tomato", "黄瓜": "cucumber", "土豆": "potato",
    "胡萝卜": "carrot", "辣椒": "pepper", "菌菇": "mushroom", "菇": "mushroom",
    "鸡蛋": "fresh eggs", "蛋": "eggs", "米": "rice", "面": "noodles",
    "牛奶": "milk", "奶": "milk", "纸巾": "tissue paper", "纸巾盒": "tissue box",
    "洗衣液": "laundry detergent", "油": "cooking oil", "大米": "rice",
    "肉": "fresh meat", "排骨": "pork ribs", "鸡": "chicken", "鱼": "fish",
    "虾": "shrimp", "海鲜": "seafood", "奶制品": "dairy products",
}


def _to_en_hint(product_hint: str) -> str:
    """把中文商品名里的品类词翻成英文（只取第一个命中的）。"""
    if not product_hint:
        return ""
    for cn, en in PRODUCT_HINTS_EN.items():
        if cn in product_hint:
            return en
    return ""


def build_bg_prompt(style: str, product_hint: str = "", lang: str = "zh") -> str:
    """
    lang="zh" → 豆包/ARK 用（它懂中文，能带更多细节）
    lang="en" → FLUX 系模型用（Pollinations 等免费通道）
    """
    if lang == "en":
        base = BG_PROMPTS_EN.get(style, BG_PROMPTS_EN["warm_kitchen"])
        hint = _to_en_hint(product_hint)
        extra = f", atmosphere related to {hint}" if hint else ""
        return base + extra
    base = BG_PROMPTS.get(style, BG_PROMPTS["warm_kitchen"])
    extra = f"，氛围与「{product_hint}」相关" if product_hint else ""
    return base + extra


# ═════════════════════════════════════════════════════════════════════
#  能力
# ═════════════════════════════════════════════════════════════════════
class BackgroundGenerator(Capability):
    id = "image_gen.background"
    name = "背景生成（AI 只做背景）"
    category = "生图"
    desc = ("用真照片做参考，生成干净背景/氛围图，供海报做底。"
            "⛔ 绝不生成商品主体、价格、中文文字。")
    inputs = ["photos", "bg_style", "product"]
    outputs = ["bg_image", "bg_meta"]
    requires = {"ARK_API_KEY": True}
    gates = ["ai_label"]
    status = "ready"

    def run(self, ctx: RunContext, inputs: dict) -> CapabilityResult:
        style = inputs.get("bg_style") or "warm_kitchen"
        photos = inputs.get("photos") or []
        if isinstance(photos, str):
            photos = [photos]
        product = inputs.get("product") or ""
        # ⛔ 中文提示词只给 ARK（豆包懂中文）
        #    免费通道（FLUX 系）**必须用英文** → 否则出图与提示词完全无关
        prompt_zh = build_bg_prompt(style, product, lang="zh")
        prompt_en = build_bg_prompt(style, product, lang="en")

        # ── 通道 1：ARK ──
        # ⛔⛔⛔ **base64 → 落盘**（2026-11-24 实测）
        #    浏览器上传的照片是 data URL，ARK 客户端要的是文件路径
        ark = ArkClient(model="5.0-flash")
        if ark.available:
            photo_paths = [self._materialize(x, ctx) for x in photos]
            photo_paths = [x for x in photo_paths if x and Path(x).exists()]
            r = ark.generate(prompt_zh, image_paths=photo_paths[:1], size="2K")
            if r.get("ok"):
                path = self._save_images(r.get("images") or [], ctx, "ark")
                if path:
                    ctx.cost(ARK_PRICE[ark.model_key], f"ARK生图 {ark.model}")
                    return CapabilityResult(
                        ok=True,
                        outputs={"bg_image": path,
                                 "bg_meta": {"backend": "ark", "model": ark.model,
                                             "style": style, "prompt": prompt_zh,
                                             "watermark": False,
                                             "ai_generated": True}},
                        notes=[{"backend": "ark", "model": ark.model}])
            ctx.warn(f"ARK 生图失败，尝试免费通道：{r.get('error')}")

        # ── 通道 2：Pollinations（⭐ 永久免费 · 无需 key） ──
        # ⛔⛔⛔ **这是商家的默认通道**（2026-11-24 实测）
        #    顺序：ARK（有 key，质量最好）→ Pollinations（免费兜底）→ 即梦 → 纯色底
        #    为什么 Pollinations 优先于即梦：
        #      · 永久免费 vs 即梦只有 200 次
        #      · 无需 key vs 即梦要 sessionid
        #      · 匿名可用，商家装完直接能用
        poll = PollinationsClient()
        if poll.available:
            r = poll.generate(prompt_en)
            if r.get("ok"):
                path = self._save_images(r.get("images") or [], ctx, "free")
                if path:
                    ctx.cost(0.0, "免费通道生图（Pollinations）")
                    return CapabilityResult(
                        ok=True,
                        outputs={"bg_image": path,
                                 "bg_meta": {"backend": "pollinations",
                                             "style": style, "prompt": prompt_en,
                                             "watermark": True,
                                             "watermark_note": "右下角带 pollinations.ai 标识"
                                                               "（反而满足《AI标识办法》第四条）",
                                             "ai_generated": True}},
                        notes=[{"backend": "pollinations", "cost": 0.0}])
            ctx.warn(f"免费通道生图失败：{r.get('error')}")

        # ── 通道 3：即梦 ──
        jm = JimengClient()
        if jm.available:
            r = jm.generate(prompt)
            if r.get("ok"):
                path = self._save_images(r.get("images") or [], ctx, "jimeng")
                if path:
                    ctx.cost(0.21, "即梦生图")
                    return CapabilityResult(
                        ok=True,
                        outputs={"bg_image": path,
                                 "bg_meta": {"backend": "jimeng", "style": style,
                                             "prompt": prompt,
                                             "ai_generated": True}},
                        notes=[{"backend": "jimeng"}])
            ctx.warn(f"即梦生图失败：{r.get('error')}")

        # ── 降级：不阻塞全流程 ──
        return CapabilityResult(
            ok=True, outputs={"bg_image": "", "bg_meta": {}},
            degrade=("免费通道暂不可用（限速 45 秒/张，或网络不通）"
                     "→ 背景图跳过，海报改用纯色/渐变底，"
                     "商品照片仍正常显示"),
            notes=[{"backend": "none"}])

    def _materialize(self, p: str, ctx: RunContext) -> str:
        """base64 data URL → 真实文件（浏览器上传场景）。"""
        if not p or not str(p).startswith("data:"):
            return str(p or "")
        try:
            import base64
            head, _, b64 = str(p).partition(",")
            if not b64:
                return ""
            low = head.lower()
            ext = ".png" if "png" in low else (".webp" if "webp" in low else ".jpg")
            OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
            d = OUTPUT_DIR / f"ref_{ctx.run_id[:8]}_{abs(hash(p)) % 99999}{ext}"
            d.write_bytes(base64.b64decode(b64))
            return str(d)
        except Exception as e:
            ctx.warn(f"参考图解码失败：{e}")
            return ""

    def _save_images(self, images: list, ctx: RunContext,
                     tag: str) -> str:
        """
        把 b64 图片落盘。返回第一张的路径。

        ⛔⛔⛔ **字段名必须兼容多种后端**（2026-11-24 实测踩到）
           ARK 返回 `b64_json`，Pollinations 我最初也写成了 `b64_json`
           → 但 Pollinations 返回的是 `b64` → **取不到值**
           → saved 为空 → 返回 "" → 上层走降级
           → 表现是"免费通道明明调通了，却说不可用"
           ⛔ **这类静默失败最难查**（没有报错，只是不生效）
           → 修法：两种字段名都认 + 失败时**明确报错**而不是静默跳过
        """
        if not images:
            return ""
        OUT = Path(os.environ.get(
            "AGENT_OUTPUT_DIR",
            str(Path(__file__).resolve().parent.parent.parent / "07_知识库" / "generated")))
        OUT.mkdir(parents=True, exist_ok=True)
        saved = []
        for i, it in enumerate(images):
            it = it or {}
            # ⛔ 兼容不同后端的字段名
            b64 = it.get("b64_json") or it.get("b64") or it.get("image_base64")
            if not b64:
                ctx.warn(f"生图结果缺少图片数据（字段名未识别：{list(it.keys())}）")
                continue
            mime = (it.get("mime") or "image/png")
            ext = ".jpg" if "jpeg" in mime or "jpg" in mime else (
                ".webp" if "webp" in mime else ".png")
            p = OUT / f"bg_{ctx.run_id[:8]}_{tag}_{i}{ext}"
            try:
                p.write_bytes(base64.b64decode(b64))
                saved.append(str(p))
            except Exception as e:
                ctx.warn(f"生图结果保存失败：{e}")
                continue
        return saved[0] if saved else ""


class ImageCapabilityCard(Capability):
    """只读的生图能力卡（供 UI 显示价格与通道状态，不实际执行）。"""

    id = "image_gen.info"
    name = "生图通道信息"
    category = "生图"
    desc = "显示当前可用通道、模型、价格与水印策略（不消耗额度）"
    inputs = []
    outputs = ["channels"]
    status = "ready"

    def run(self, ctx: RunContext, inputs: dict) -> CapabilityResult:
        ark = ArkClient()
        jm = JimengClient()
        poll = PollinationsClient()
        channels = [
            {"id": "ark", "name": "火山方舟 ARK（质量最好）",
             "available": ark.available,
             "models": ARK_MODELS, "price_per_image": ARK_PRICE,
             "watermark": "watermark:false 可关（官方参数）",
             "note": "交互编辑 / 原生RGBA / 图层拆分 / 最大 IPM 500"},
            {"id": "pollinations", "name": "免费通道 Pollinations（默认）",
             "available": poll.available,
             "price_per_image": {"free": 0},
             "watermark": "右下角带 pollinations.ai 标识（=自动合规）",
             "note": "⭐永久免费·匿名·无需key·768×768·约2/3概率成功（自动重试5次）"},
            {"id": "jimeng", "name": "即梦 AI（兜底）",
             "available": jm.available,
             "price_per_image": {"free_quota": 200, "paid": 0.22},
             "watermark": "会员权益才去除",
             "note": "免费体验额度 200 次，并发 1"},
        ]
        return CapabilityResult(ok=True, outputs={"channels": channels})


CAPABILITIES = [BackgroundGenerator(), ImageCapabilityCard()]


if __name__ == "__main__":
    ark = ArkClient()
    jm = JimengClient()
    print("=== 生图通道状态 ===")
    print(f"ARK 可用: {ark.available}  模型: {ark.model}")
    print(f"即梦可用: {jm.available}")
    print("\n提示词样例:")
    for k in BG_PROMPTS:
        print(f"  [{k}] {build_bg_prompt(k, '土鸡蛋')[:60]}...")
