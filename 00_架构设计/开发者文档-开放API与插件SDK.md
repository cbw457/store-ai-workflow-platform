# 开放 API 与插件 SDK · 开发者文档

> 2026-11-24 · 专业版功能
> ⛔ **本文档给开发者看，不是给商家看**

---

# 第一部分 · 开放 API

## 1.1 开通

「订阅与额度」页 → 「开放 API」→ 生成密钥。

- 密钥形如 `sgai_xxxxxxxxxxxxxxxx`
- ⛔ **明文只显示一次**，之后列表里只显示 `sgai_xxx••••abcd`
- 丢失只能重新生成（数据库里存的是 sha256）

## 1.2 鉴权

所有接口（除 `/api/health` 和静态资源）都要带：

```
Authorization: Bearer sgai_xxxxxxxxxxxxxxxx
```

## 1.3 核心接口

### 跑一个智能体（最常用）

```http
POST /api/agents/groupon/run
Authorization: Bearer sgai_xxx
Content-Type: application/json

{
  "tenant": "shop_0001",
  "inputs": {
    "product": "红富士苹果",
    "price": "29.9",
    "unit": "元/箱",
    "brand": "佳佳鲜",
    "deadline": "今晚 9 点",
    "pickup": "小区自提点",
    "trust": "山东烟台栖霞直发,坏果包赔",
    "origin": "山东烟台栖霞",
    "variant_count": 3,
    "bg_style": "clean_table"
  }
}
```

响应：

```json
{
  "run_id": "run_8f3a2b1c",
  "status": "done",
  "cost_yuan": 0.0,
  "outputs": {
    "copy_variants": [ { "text": "...", "dims": {...} } ],
    "poster": { "png": "C:\...\poster_run_8f3a2b1c.png" },
    "bg_image": "C:\...\bg_run_8f3a2b1c_free_0.jpg",
    "bg_meta": { "backend": "pollinations", "watermark": true },
    "compliance_report": { "passed": true, "text": "..." },
    "facts": { "deadline": "今晚 9 点", "pickup": "小区自提点" }
  }
}
```

### 反馈「好 / 不好」

```http
POST /api/artifacts/{artifact_id}/rate
{ "tenant": "shop_0001", "rating": 1 }
```

⭐ **这个接口是整个平台的复利来源** —— 商家点得越多，下一次文案越准。

### 其他

| 接口 | 说明 |
|---|---|
| `GET /api/agents` | 智能体列表 |
| `GET /api/runs?tenant=` | 运行记录 |
| `GET /api/artifacts?tenant=` | 产出物列表 |
| `GET /api/knowledge/docs?tenant=` | 业务事实库 |
| `POST /api/knowledge/docs` | 写业务事实 |
| `GET /api/billing/subscription?tenant=` | 当前订阅与配额 |
| `GET /api/openapi/spec` | OpenAPI 3.1 规范 |

## 1.4 限流

| 维度 | 上限 |
|---|---|
| 单 Key | **20 次/分钟** |
| 每日总额 | 看订阅档位（专业版 2000/日） |

超限返回 `429` + `Retry-After` 秒数。

## 1.5 错误码

| 码 | 含义 | 处理 |
|---|---|---|
| 401 | 密钥无效/已吊销 | 检查 Authorization 头 |
| 402 | 功能未解锁（档位不够） | 读 `upgrade_required` 字段 |
| 429 | 限流 | 按 `Retry-After` 退避重试 |
| 400 | 参数不对 | 看 `error` 字段 |

⛔ **`status: "blocked"` 不代表出错** —— 那是**合规闸门拦住了**，
`outputs.compliance_report` 里有拦截原因和法条依据。

## 1.6 Webhook

```http
POST /api/openapi/webhooks
{ "tenant": "shop_0001", "url": "https://your-server/hook", "events": ["run.done"] }
```

投递时带签名头：

```
X-SGAI-Signature: t=1732500000,v1=<hmac_sha256_hex>
```

⭐ **验签算法**（接收方必须实现）：

```python
import hmac, hashlib
def verify(secret: str, body: str, header: str, tolerance: int = 300) -> bool:
    parts = dict(p.split("=", 1) for p in header.split(","))
    ts, got = parts.get("t", ""), parts.get("v1", "")
    if abs(time.time() - float(ts)) > tolerance:
        return False                      # 防重放
    msg = f"{ts}.{body}".encode()
    want = hmac.new(secret.encode(), msg, hashlib.sha256).hexdigest()
    return hmac.compare_digest(want, got)
```

- **幂等**：每次投递带 `event_id`，重复投递请按此去重
- **失败退避**：连续失败会重试，网络恢复后仍会补投

---

# 第二部分 · 插件 SDK

## 2.1 一个插件长什么样

```
myplugin/
├── manifest.yaml      ← 元信息
├── capabilities.py    ← 能力实现
└── README.md          ← 可选
```

**就这两样。不用碰平台任何代码。**

## 2.2 manifest.yaml

```yaml
id: fruit.quality              # 唯一 id，必须带前缀
name: 水果品控包
version: 0.1.0
vendor: 某某科技
source: local                  # local / official
summary: 产地分级、糖度检测、坏果判定
icon: "🍑"
requires: ""                   # 需要哪个权益（留空 = 所有档位可用）
agents: []                     # 附带的智能体模板
provides:
  - fruit.quality.grade
depends: []
min_platform: "1.0"
```

## 2.3 capabilities.py

```python
import sys
from pathlib import Path

# 让插件能复用平台核心（Capability 契约）
_CORE = Path(__file__).resolve().parent.parent.parent / "01_平台核心"
if _CORE.is_dir() and str(_CORE) not in sys.path:
    sys.path.insert(0, str(_CORE))

from capability import Capability, CapabilityResult, RunContext


class GradeCapability(Capability):
    id = "fruit.quality.grade"
    name = "水果分级"
    category = "行业"
    desc = "按糖度和果径定级"
    inputs = ["fruit", "sugar"]
    outputs = ["grade"]
    status = "ready"

    def run(self, ctx: RunContext, inputs: dict) -> CapabilityResult:
        sugar = inputs.get("sugar") or 0
        grade = "特级" if sugar >= 15 else "一级" if sugar >= 13 else "等外"

        ctx.cost(0.0, "水果分级（本地计算）")
        return CapabilityResult(ok=True, outputs={"grade": grade})


CAPABILITIES = [GradeCapability()]
```

## 2.4 写插件的 5 个坑

| # | 坑 | 后果 | 正确做法 |
|---|---|---|---|
| 1 | `inputs` 声明的字段运行时才保证有值 | KeyError | 一律 `inputs.get("x")` |
| 2 | 失败时抛异常 | 被当成"步骤失败"，整个流程中断 | 返回 `ok=False` + `degrade` 说明 |
| 3 | 忘了 `ctx.cost()` | 台账里成本显示 0，商家看不到花了多少 | 有成本就记 |
| 4 | 直接写数据库 | **破坏多租户隔离** | 数据交给平台处理 |
| 5 | `id` 和别的插件撞了 | 后加载的覆盖前面的 | 用前缀（`fruit.` / `shop.xx.`） |

## 2.5 生成脚手架

```bash
python 01_平台核心/plugin_sdk.py
```

会生成一个**能直接跑**的最小插件（manifest + capabilities + README）。

## 2.6 安装

把插件目录复制到：

```
%APPDATA%\SocialGroupAI\plugins\<插件 id>\
```

然后在平台里点「重新装载」，或重启。**不需要改任何平台代码。**

## 2.7 发布成可售包

在 `01_平台核心/pack_catalog.py` 的 `PACK_COPY` 里补商业文案；
包目录会自动出现在商家的「行业功能包」页。

---

# 第三部分 · 常见问题

**Q：插件会不会拖垮平台？**
能力是同步调用的。**别在插件里做网络长请求**（生图除外）——
阻塞整个流程。耗时操作要放后台并回写结果。

**Q：插件能改平台核心吗？**
不能，也不该。平台核心只认能力契约。

**Q：插件代码安全吗？**
⚠️ **插件会执行任意 Python 代码。**
→ 平台方发布的包（`source: official`）经过审核；
→ 商家自装的包（`source: local`）**商家自己负责**。
→ 只装你信得过的。

**Q：免费版能用插件吗？**
不能。`feat.plugin_sdk` 是专业版权益。
→ 但**官方行业包在免费档也能用**（买了包就解锁，与档位无关）。
