# -*- coding: utf-8 -*-
"""
接口服务（HTTP + SSE）
======================

给中控面板（浏览器 UI）用的后端。

⛔ **不引入 Web 框架**：用标准库 `http.server`。
   理由：商家机器上不想装 Flask/FastAPI/uvicorn 及其依赖树
   → 打包 exe 时体积可控、启动快、零安装依赖。

接口清单（= 平台的对外能力）：
  GET  /api/health              健康检查
  GET  /api/agents               智能体列表（含能力卡）
  GET  /api/agents/<id>          某个智能体详情（步骤 + 闸门）
  GET  /api/capabilities         能力目录
  GET  /api/gates                闸门目录（含法规依据）
  POST /api/agents/<id>/run      跑一个智能体
  GET  /api/runs                 运行记录
  GET  /api/runs/<id>            某次运行详情
  POST /api/artifacts/<id>/rate  老板点「好/不好」
  GET  /api/knowledge/docs       知识库（业务事实）
  POST /api/knowledge/docs       新增/修改业务事实
  DELETE /api/knowledge/docs/<id>  删除
  GET  /api/knowledge/scores     效果反馈（维度表现）
  GET  /api/settings             平台设置（含生图通道状态）
  POST /api/settings/keys        保存商家自己的 API Key
"""

from __future__ import annotations

import json
import mimetypes
import os
import secrets
import threading
import time
import traceback
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# ══════════════════════════════════════════════════════════════════════
#  PWA 架构边界（2026-11-26）
#  ⛔⛔⛔ **本服务是 PWA 的唯一后端依赖**
#     · PWA（浏览器 / 桌面图标）**仅前端形态**，**无后端能力**
#     · 离线缓存**只存 UI 静态资源** → 业务操作**必须本服务在线**
#     · 本地自测时本服务在**商家自己的 PC 上**
#       → ⛔ **PC 关机 → PWA 全部断连**（手机端同样断）
#     · 商用后端**上云 7×24h 独立运行** → 断连只发生在后端故障时
#     · ⛔ **不支持离线业务** —— 快照/技能调用/数据读写全在这里
#     · PC 与移动端**共用同一份后端数据** → 这就是双端互通的实现方式
# ══════════════════════════════════════════════════════════════════════

sys_path = str(ROOT / "01_平台核心")
if sys_path not in os.sys.path:
    os.sys.path.insert(0, sys_path)

from capability import CapabilityRegistry          # noqa: E402
from skill_library import get_library as get_skill_library  # noqa: E402
from merchant_templates import get_store as get_template_store  # noqa: E402
# ⭐ 商家端可见性过滤（单一事实源 · 2026-11-27）
from merchant_visibility import merchant_provenance  # noqa: E402
from agent_registry import AgentRegistry           # noqa: E402
from gates import GateRegistry                     # noqa: E402
from ledger import Ledger                          # noqa: E402
from orchestrator import Orchestrator              # noqa: E402
from entitlements import (Entitlement, EntitlementStore,  # noqa: E402
                          capability_entitlement, PLAN_ORDER, PLANS,
                          plan_rank)
from openapi import (ApiKeyStore, RateLimiter,       # noqa: E402
                     WebhookStore)
from plugins import PluginManager, PackStore       # noqa: E402
from license import (verify_license, parse_card,   # noqa: E402
                     machine_fingerprint)
from llm_gateway import get_gateway                 # noqa: E402
from router import get_router, get_catalog          # noqa: E402
from chat_agent import ChatAgent, UnknownDemandPool  # noqa: E402
from auth_accounts import (get_account_store, ensure_default_accounts,  # noqa: E402
                           public_session, ROLE_ADMIN, ROLE_MERCHANT)
from auth_ext import (get_ext_store, normalize_phone, valid_phone,  # noqa: E402
                      wechat_configured)

WEB_DIR = ROOT / "06_中控面板"
HOST = os.environ.get("AGENT_HOST", "127.0.0.1")
PORT = int(os.environ.get("AGENT_PORT", "8945"))


# ═════════════════════════════════════════════════════════════════════
#  平台实例
# ═════════════════════════════════════════════════════════════════════
class Platform:
    def __init__(self):
        self.caps = CapabilityRegistry()
        self.gates = GateRegistry()
        self.agents = AgentRegistry(capability_registry=self.caps,
                                    gate_registry=self.gates)
        self.ledger = Ledger()
        # ⭐ 商业化组件（订阅 / 插件 / 开放 API）
        self.entitlement = Entitlement(EntitlementStore())
        self.plugins = PluginManager()
        self.packs = PackStore()
        self.api_keys = ApiKeyStore()
        self.webhooks = WebhookStore()
        self.limiter = RateLimiter()
        # ⭐ 遥测（点击埋点 / 错误 / 反馈）—— 本地存储，不上传
        try:
            from telemetry import Telemetry
            self.telemetry = Telemetry()
        except Exception:
            class _Null:
                def track(self, *a, **k): return -1
                def feedback(self, *a, **k): return -1
            self.telemetry = _Null()
        self.orch = Orchestrator(self.caps, self.agents, self.gates,
                                 ledger=self.ledger, knowledge=self.ledger,
                                 entitlement=self.entitlement)
        # ⭐ 编排器接上遥测（每次运行/每步自动记录）
        self.orch.telemetry = self.telemetry
        # ══════════════════════════════════════════════════════════
        #  问答层（中转站模式的核心入口）
        # ══════════════════════════════════════════════════════════
        #  ⛔ 为什么放在 Platform 里：问答入口要复用同一个 orchestrator
        #     → 问答触发的任务和面板触发的任务走**同一套流水线 + 同一套闸门**
        #     → 不会出现「面板里合规、问答里不管合规」的双标
        self.gateway = get_gateway(entitlement=self.entitlement)
        self.catalog = get_catalog()
        # ⛔ 中台技能库（启用/停用/排序 + 同义词库）
        self.skill_lib = get_skill_library()
        self.catalog.apply_skill_states()
        # ⭐ 商家自定义模板（受限编辑器）
        #    ⛔ 注入 entitlement → 付费墙在**服务端**生效
        #    → 只有「品牌定制包」及以上能用编辑器
        self.templates = get_template_store(entitlement=self.entitlement)
        self.router = get_router()
        self.demand_pool = UnknownDemandPool()
        # ══════════════════════════════════════════════════════════
        #  ⭐ 账号 + 会话（2026-11-26 PC/移动 PWA 双端统一登录）
        #  ⛔ 服务端持有**权威 tenant** → 前端自报 tenant 不再作为身份依据
        #  ⛔ 账号库异常 → fail-closed（不放行）
        self.accounts = get_account_store()
        self.seeded_accounts = ensure_default_accounts()
        # ⭐ 扩展登录（手机号验证码 / 微信授权）—— 旁挂，不改原登录链路
        self.auth_ext = get_ext_store()
        # ⭐⭐⭐ **轮子 cron 独立调度器**（2026-11-26 阶段四）
        #   ⛔ 待机零 LLM token：只有到点才执行
        #   ⛔ 启动失败**不阻塞**平台（fail-soft）
        try:
            from wheel_cron import get_cron_scheduler
            self.cron_sched = get_cron_scheduler()
            self.cron_sched.start(interval=30)
        except Exception:
            self.cron_sched = None
        self.chat = ChatAgent(router=self.router, catalog=self.catalog,
                              pool=self.demand_pool, orchestrator=self.orch,
                              gateway=self.gateway,
                              entitlement=self.entitlement)
        self.started_at = time.time()
        self.reload()

    def reload(self):
        cr = self.caps.discover()
        # ⭐ 插件能力并入能力注册表（行业包装上就多一批能力）
        pr = self.plugins.discover()
        plr = self.plugins.load_capabilities(self.caps)
        cr["loaded"] = len(self.caps._caps)
        ar = self.agents.load_all()
        return {"capabilities": cr, "agents": ar,
                "plugins": pr, "plugin_caps": plr}


PLATFORM = Platform()


# ═════════════════════════════════════════════════════════════════════
#  HTTP 处理
# ═════════════════════════════════════════════════════════════════════
class Handler(BaseHTTPRequestHandler):
    server_version = "AgentPlatform/1.0"

    def log_message(self, fmt, *args):
        pass          # 静默（面板刷新很频繁，会刷屏）

    # ── 工具 ──
    def _json(self, data, code=200):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _body(self) -> dict:
        try:
            n = int(self.headers.get("Content-Length") or 0)
            if not n:
                return {}
            return json.loads(self.rfile.read(n).decode("utf-8"))
        except Exception:
            return {}

    # ══════════════════════════════════════════════════════════
    #  ⭐ 会话鉴权（2026-11-26 · PC/移动 PWA 双端统一登录）
    # ══════════════════════════════════════════════════════════
    def _session(self):
        """
        ⭐ **解析登录会话**（服务端权威）

        ⛔⛔⛔ **三条不可越过的边界**
          ① **双轨制**：没登录 → 返回 None → **保持改造前的匿名行为**
             （既有基线、test_exe_e2e 等无 token 的调用路径**零破坏**）
          ② **商家强制隔离**：商家带有效 token → 服务端**强制**用权威 tenant
             → 前端自报 tenant **不再作为身份依据**（防越权）
          ③ **管理员不降权**：admin 是平台方 → 保留其全局视角（看全部）
             → 商家看不到别人的数据，管理员能看（超级中控后台同款权限）

        ⛔ 会话库异常 → 返回 None（**不静默放行成别的身份**）
        """
        token = (self.headers.get("X-Auth-Token") or "").strip()
        if not token:
            return None
        try:
            sess = PLATFORM.accounts.resolve_session(token)
        except Exception:
            return None
        return sess

    def _apply_auth(self, sess, q: dict, body: dict) -> None:
        """
        ⭐ **把权威 tenant 写回请求参数**

        → 49 处 `body.get("tenant")` **一处都不用改**（零回归风险）
        → 商家：强制覆盖为自己租户（跨设备一致 + 越权防护）
        → 管理员：显式指定则尊重（平台方可查看指定商家），
           未指定则用管理员自己的租户

        ⛔⛔⛔ **类型陷阱（必须处理）**
           · `q` 来自 `parse_qs` → 值是 **list**（代码写 `(q.get("tenant") or
             ["default"])[0]`）
           · `body` 来自 JSON → 值是 **标量**
           → 写回时必须**分别处理**，否则 `[0]` 会把字符串切成首字符
        """
        if not sess:
            return
        t = sess.get("tenant") or ""
        if not t:
            return

        # ── query（list 值）──
        if sess.get("role") == ROLE_ADMIN:
            cur = (q.get("tenant") or [])
            empty = (not cur or not str(cur[0]).strip())
            if empty:
                q["tenant"] = [t]
        else:
            q["tenant"] = [t]

        # ── body（标量值）──
        if sess.get("role") == ROLE_ADMIN:
            cur = body.get("tenant")
            if not (isinstance(cur, str) and cur.strip()):
                body["tenant"] = t
        else:
            body["tenant"] = t

    # ══════════════════════════════════════════════════════════
    #  ⭐ 账号 / 会话 payload（2026-11-26 · PC + 移动 PWA 统一登录）
    # ══════════════════════════════════════════════════════════
    def _client_ip(self) -> str:
        """取客户端 IP（仅用于登录审计留痕）。"""
        try:
            fwd = self.headers.get("X-Forwarded-For") or ""
            if fwd:
                return fwd.split(",")[0].strip()[:64]
            return (self.client_address[0] or "")[:64]
        except Exception:
            return ""

    def _client_ua(self) -> str:
        try:
            return (self.headers.get("User-Agent") or "")[:300]
        except Exception:
            return ""

    def _client_device(self) -> str:
        """设备标识（前端本地生成的安装 ID，用于审计留痕）。"""
        try:
            return (self.headers.get("X-Device-Id") or "")[:64]
        except Exception:
            return ""

    def _login_payload(self, body: dict) -> dict:
        """
        ⭐ **登录**

        ⛔ 失败计数 / 锁定规则由 `auth_accounts` 统一管（不重复实现）
        ⛔ **口令错误不区分"账号不存在"和"密码错"**（防账号枚举）
        ⛔ fail-closed：账号库异常 → 拒绝（不放行）
        """
        username = str(body.get("username") or "").strip()
        password = str(body.get("password") or "")
        device = str(body.get("device") or "")
        if not username or not password:
            return {"ok": False, "error": "请输入账号和密码",
                    "code": "missing_fields"}
        try:
            r = PLATFORM.accounts.login(
                username, password, device=device,
                ua=self._client_ua(), ip=self._client_ip())
        except Exception as e:
            return {"ok": False,
                    "error": f"登录服务异常（{type(e).__name__}）",
                    "code": "server_error"}
        if not r.get("ok"):
            return r
        return {"ok": True, "token": r["token"], "session": public_session(r)}

    def _session_payload(self, sess: dict | None) -> dict:
        """当前会话状态（未登录 → authenticated=False）。"""
        if not sess:
            return {"ok": True, "authenticated": False,
                    "note": "未登录（保持改造前的匿名访问模式）"}
        d = public_session(sess)
        d["ok"] = True
        d["authenticated"] = True
        return d

    def _logout_payload(self) -> dict:
        token = (self.headers.get("X-Auth-Token") or "").strip()
        ok = False
        if token:
            try:
                ok = PLATFORM.accounts.logout(token)
            except Exception:
                ok = False
        return {"ok": True, "logged_out": ok}

    def _accounts_payload(self) -> dict:
        """账号列表（**仅管理员可见**）。"""
        sess = self._session()
        if not sess or sess.get("role") != ROLE_ADMIN:
            return {"ok": False, "error": "仅管理员可查看账号列表",
                    "code": "forbidden"}
        try:
            return {"ok": True, "accounts": PLATFORM.accounts.list_accounts()}
        except Exception as e:
            return {"ok": False, "error": f"读取失败（{type(e).__name__}）"}

    # ══════════════════════════════════════════════════════════
    #  ⭐ 扩展登录 payload（2026-11-26 阶段一）
    #  ⛔ 手机号 / 微信 → 权威 tenant → **复用同一套 token 签发**
    # ══════════════════════════════════════════════════════════
    def _auth_methods_payload(self) -> dict:
        """
        ⭐ **可用登录方式**（前端按此渲染 Tab）

        ⛔ 微信未配置 appid/secret → 前端显示"未接入"（不假装可用）
        """
        return {
            "ok": True,
            "methods": [
                {"id": "password", "name": "账号密码登录", "enabled": True},
                {"id": "sms", "name": "手机号验证码登录", "enabled": True},
                {"id": "wechat", "name": "微信登录",
                 "enabled": wechat_configured(),
                 "note": "" if wechat_configured()
                         else "平台尚未配置微信开放平台（AppID/Secret）"},
            ],
            "wechat_configured": wechat_configured(),
        }

    # ══════════════════════════════════════════════════════════
    #  ⭐ 轮子市场（商家端**只读** · 2026-11-26 阶段二）
    # ══════════════════════════════════════════════════════════
    @staticmethod
    def _prov_label_of(prov: dict) -> str:
        """
        ⭐ **统一的溯源标签**（清单与详情共用）

        格式：【类型·来源】
        ⛔ 类型用**英文枚举**（community_import / preset_template）
           → 与资产库一致，管理员后台也是这个口径
        """
        prov = prov or {}
        t = str(prov.get("type") or "")
        src = str(prov.get("source") or "")
        if not t:
            return "未标注"
        return f"【{t}·{src}】" if src else f"【{t}】"

    def _workflow_market_payload(self, q: dict) -> dict:
        """
        ⭐ **轮子清单**（商家端只读）

        ⛔ **只返回已上架的轮子**（`list_for_merchant` 内部强制过滤）
        ⛔ **不暴露内部字段**（溯源 url / 节点细节 / 守卫结论）
        """
        try:
            from workflow_registry import get_asset_store
            st = get_asset_store()
            items = st.list_for_merchant(
                scene=(q.get("scene") or [""])[0],
                industry=(q.get("industry") or [""])[0])
        except Exception as e:
            return {"ok": False, "error": f"读取失败（{type(e).__name__}）"}
        return {"ok": True, "workflows": items, "count": len(items),
                "note": "商家可查看与调用已上架轮子；编辑与上架由平台管理员负责"}

    def _workflow_preview_payload(self, q: dict) -> dict:
        """
        ⭐ **轮子详情**（商家端只读）

        ⛔ 只给**已上架**轮子的展示信息 + 入参清单 + 缺参引导话术
        ⛔ **不给**节点链实现细节（那是管理员资产）
        """
        aid = (q.get("id") or [""])[0]
        try:
            from workflow_registry import get_asset_store
            st = get_asset_store()
            wf = st.load(aid)
            if not wf:
                return {"ok": False, "error": "轮子不存在", "code": "not_found"}
            if str(wf.get("status")) != "listed":
                # ⛔ 未上架 → 商家看不到（与清单口径一致）
                return {"ok": False, "error": "该轮子未上架",
                        "code": "not_listed"}
            skill = st.load_skill(aid) or {}
        except Exception as e:
            return {"ok": False, "error": f"读取失败（{type(e).__name__}）"}
        return {
            "ok": True,
            "id": aid,
            "name": wf.get("name"),
            "desc": wf.get("desc"),
            "scene": wf.get("scene"),
            "scene_name": skill.get("scene_name", ""),
            "tags": wf.get("tags") or [],
            "required_slots": skill.get("required_slots") or [],
            "slots": skill.get("slots") or [],
            "missing_slots_prompt": skill.get("missing_slots_prompt") or "",
            # ⭐ 溯源标签与**清单接口口径一致**（2026-11-26 修正）
            #   → 清单给「【community_import·来源】」，详情给「开源社区导入」
            #   → 商家点进详情看到的不一样 → 体验割裂
            "prov_label": self._prov_label_of(wf.get("provenance") or {}),
        }

    def _workflow_demand_payload(self, body: dict) -> dict:
        """
        ⭐ **上报无匹配工作流的需求**（商家侧自动调用）

        ⛔ 这是需求看板的**唯一数据来源**
        ⛔ 商家端**只能上报**，不能读别人的需求
        """
        query = str(body.get("query") or "").strip()
        if not query:
            return {"ok": False, "error": "query 不能为空"}
        industry = str(body.get("industry") or "")
        # ⛔ 行业由服务端权威 tenant 推导（不采信前端自报）
        sess = self._session()
        tenant = (sess or {}).get("tenant") or body.get("tenant") or ""
        try:
            from workflow_registry import get_asset_store
            r = get_asset_store().report_demand(
                tenant, query, industry=industry,
                scene_hint=str(body.get("scene") or ""))
        except Exception as e:
            return {"ok": False, "error": f"上报失败（{type(e).__name__}）"}
        return r


    def _sms_send_payload(self, body: dict) -> dict:
        """
        ⭐ **发送验证码**

        ⛔ 限流 / 防刷 / 黑名单全部在 `auth_ext.send_code` 里（单一实现）
        ⛔ **明文码只在本地 console 通道回显**（正式通道不回显）
        """
        phone = str(body.get("phone") or "")
        channel = str(body.get("channel") or "console")
        try:
            r = PLATFORM.auth_ext.send_code(
                phone, ip=self._client_ip(), ua=self._client_ua(),
                channel=channel)
        except Exception as e:
            return {"ok": False,
                    "error": f"验证码服务异常（{type(e).__name__}）",
                    "code": "server_error"}
        if not r.get("ok"):
            PLATFORM.accounts.audit_login(
                f"phone:{normalize_phone(phone)}", "",
                "sms_send_fail", str(r.get("code") or ""),
                self._client_ip(), self._client_ua())
            return r
        PLATFORM.accounts.audit_login(
            f"phone:{normalize_phone(phone)}", "", "sms_send_ok", "",
            self._client_ip(), self._client_ua())
        return r

    def _sms_verify_payload(self, body: dict) -> dict:
        """
        ⭐ **手机号 + 验证码登录**

        ⛔ 验证码错误 5 次 → 锁定（与账号密码一致）
        ⛔ 首次登录 → **自动注册**（分配权威 tenant）
        ⛔ 已绑定 → 复用原 tenant（跨设备互通）
        """
        phone = str(body.get("phone") or "")
        code = str(body.get("code") or "")
        p = normalize_phone(phone)
        try:
            v = PLATFORM.auth_ext.verify_code(p, code)
        except Exception as e:
            return {"ok": False, "error": f"校验服务异常（{type(e).__name__}）",
                    "code": "server_error"}
        if not v.get("ok"):
            PLATFORM.accounts.audit_login(
                f"phone:{p}", "", "sms_verify_fail",
                str(v.get("code") or ""), self._client_ip(), self._client_ua())
            return v
        try:
            return self._issue_identity_session("phone", p, p,
                                                display_name=f"商家{p[-4:]}")
        except Exception as e:
            return {"ok": False, "error": f"登录失败（{type(e).__name__}）",
                    "code": "server_error"}

    def _wechat_oauth_payload(self, body: dict) -> dict:
        """
        ⭐ **微信授权登录**（回调）

        ⛔ **只取 openid** —— 不申请昵称/头像/手机号/位置等任何额外信息
        ⛔ 未配置 AppID/Secret → 明确报"未接入"（不假装成功）
        ⛔ code 换 openid 的真实调用在 `wechat_openid.py`（无网络时
           走**本地模拟通道**，仅限本地自测，已显式标注）
        """
        code = str(body.get("code") or "")
        ticket = str(body.get("ticket") or "")
        if not code:
            return {"ok": False, "error": "缺少微信授权码", "code": "missing_code"}
        try:
            from wechat_openid import exchange_code_for_openid
        except Exception as e:
            return {"ok": False,
                    "error": f"微信授权模块不可用（{type(e).__name__}）",
                    "code": "module_missing"}
        try:
            r = exchange_code_for_openid(code)
        except Exception as e:
            return {"ok": False, "error": f"微信授权失败（{type(e).__name__}）",
                    "code": "server_error"}
        if not r.get("ok"):
            return r
        openid = r.get("openid") or ""
        try:
            out = self._issue_identity_session(
                "wechat", openid, openid,
                display_name="微信商家")
        except Exception as e:
            return {"ok": False, "error": f"登录失败（{type(e).__name__}）",
                    "code": "server_error"}
        # ⭐ 核销票据（一次性，防重放）
        if ticket:
            try:
                PLATFORM.auth_ext.consume_wechat_ticket(ticket)
            except Exception:
                pass
        return out

    def _wechat_qrcode_payload(self) -> dict:
        """
        ⭐ **PC 端微信扫码登录：生成二维码**

        ⛔ 二维码内容 = 授权 URL（内含**一次性 ticket**）
        ⛔ 二维码库不可用 → **明确报错 + 同时给出可点击链接**
           → 前端显示链接兜底（用户点一下同样能登录）
           → ⛔ 绝不显示空白 / 假二维码
        ⛔ 未接入微信开放平台 → 走**本地模拟通道**（页面明确标注"模拟"）
        """
        try:
            t = PLATFORM.auth_ext.create_wechat_ticket(
                ip=self._client_ip())
        except Exception as e:
            return {"ok": False, "error": f"生成失败（{type(e).__name__}）",
                    "code": "server_error"}
        ticket = t.get("ticket") or ""
        try:
            from wechat_openid import build_authorize_url
            url = build_authorize_url(ticket)
        except Exception as e:
            return {"ok": False, "error": f"生成失败（{type(e).__name__}）",
                    "code": "server_error"}

        out = {"ok": True, "ticket": ticket, "url": url,
               "expires_in": t.get("expires_in", 300),
               "mock": not wechat_configured()}
        # ⭐ 二维码（失败也不影响链接兜底）
        try:
            from qr_svg import to_data_uri, engine_name
            out["qr"] = to_data_uri(url)
            out["qr_engine"] = engine_name()
        except Exception as e:
            out["qr"] = ""
            out["qr_error"] = f"二维码生成不可用（{type(e).__name__}）"
            out["qr_engine"] = "unavailable"
        return out

    def _wechat_mock_page(self, q: dict) -> None:
        """本地模拟授权页（未接入微信时的自测通道）。"""
        ticket = (q.get("state") or [""])[0]
        try:
            from wechat_openid import wechat_mock_page
            html = wechat_mock_page(ticket)
        except Exception as e:
            self._json({"error": f"模拟页不可用（{type(e).__name__}）"}, 500)
            return
        body = html.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _wechat_poll_payload(self, q: dict) -> dict:
        """PC 扫码轮询（扫码后前端轮询这个接口拿 token）。"""
        ticket = (q.get("ticket") or [""])[0]
        if not ticket:
            return {"ok": False, "error": "缺少 ticket", "code": "missing"}
        try:
            t = PLATFORM.auth_ext.get_wechat_ticket(ticket)
        except Exception as e:
            return {"ok": False, "error": f"查询失败（{type(e).__name__}）",
                    "code": "server_error"}
        if not t:
            return {"ok": False, "error": "票据不存在或已过期",
                    "code": "no_ticket"}
        if float(t.get("expires_at") or 0) < time.time():
            return {"ok": False, "error": "二维码已过期，请刷新",
                    "code": "expired"}
        if not t.get("openid"):
            return {"ok": False, "error": "尚未扫码", "code": "waiting"}
        if int(t.get("used") or 0):
            return {"ok": False, "error": "票据已使用", "code": "used"}
        return {"ok": True, "scanned": True, "openid": t.get("openid")}

    def _issue_identity_session(self, kind: str, subject: str, tenant: str,
                                display_name: str = "") -> dict:
        """
        ⭐ **为手机号/微信身份签发会话**（共用的落点）

        ⛔⛔⛔ **租户分配规则（关键）**
          ① 身份**已绑定** → 复用原 tenant（跨设备数据互通）
          ② 身份**未绑定** → 分配**确定性 tenant**（`t_phone_138xxxx` /
             `t_wechat_<openid前12位>`）
             → 确定性 = 同一身份在任何设备上首次登录都是同一个租户
             → ⛔ 不同身份 → 不同 tenant → **数据完全隔离**

        ⛔ **多方式互通**：手机号与微信绑定到同一 tenant 后，
           两种方式登录看到同一份数据
        ⛔ token 复用 `AccountStore.issue_session` → 与密码登录**完全同构**
        """
        ext = PLATFORM.auth_ext
        ident = ext.resolve_identity(kind, subject)
        if ident:
            tenant = ident["tenant"]
            display_name = ident.get("display_name") or display_name
        else:
            tenant = f"t_{kind}_{subject[-12:]}" if kind == "phone" \
                else f"t_{kind}_{str(subject)[:16]}"
            # ⛔ 绑定失败（极小概率冲突）→ 明确报错，不覆盖别人租户
            ext.bind_identity(kind, subject, tenant, display_name)

        # 确保有账号行（管理端可见）
        username = f"{kind}_{subject}"
        acc = PLATFORM.accounts.ensure_account_for_identity(
            username, tenant, role=ROLE_MERCHANT,
            display_name=display_name or username)
        role = acc.get("role") or ROLE_MERCHANT

        sess = PLATFORM.accounts.issue_session(
            username, tenant, role=role,
            device=self._client_device(), ua=self._client_ua(),
            ip=self._client_ip())
        PLATFORM.accounts.audit_login(
            username, tenant, f"{kind}_login_ok", "", self._client_ip(),
            self._client_ua())
        out = public_session({
            "username": username, "tenant": tenant, "role": role,
            "expires_at": sess.get("expires_at", 0)})
        out["login_method"] = kind
        return {"ok": True, "token": sess["token"], "session": out}



    def _static(self, rel: str):
        rel = rel.lstrip("/") or "index.html"
        f = (WEB_DIR / rel).resolve()
        # ⛔ 防目录穿越
        try:
            f.relative_to(WEB_DIR.resolve())
        except ValueError:
            self._json({"error": "非法路径"}, 400)
            return
        if not f.is_file():
            self._json({"error": "not found"}, 404)
            return
        ctype = mimetypes.guess_type(str(f))[0] or "application/octet-stream"
        # ⭐ PWA 资源（2026-11-26）
        if f.suffix == ".webmanifest":
            ctype = "application/manifest+json"
        elif f.suffix == ".png":
            ctype = "image/png"
        if ctype.startswith("text/") or ctype in ("application/javascript",
                                                  "application/json",
                                                  "application/manifest+json"):
            ctype += "; charset=utf-8"
        data = f.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        # ⭐ PWA：service worker 与 manifest 不能 no-store
        #   → SW 自己管缓存；manifest 要能被浏览器读到
        # ⛔ **只发一次 Cache-Control**（发两次会让浏览器丢弃其它头）
        if f.name in ("sw.js", "manifest.webmanifest"):
            self.send_header("Cache-Control", "no-cache")
        else:
            self.send_header("Cache-Control", "no-store, must-revalidate")
        # ⭐⭐⭐ **Service-Worker-Allowed: /**（2026-11-26 实测踩到）
        #   SW 在 /static/sw.js → 默认最大 scope 是 /static/
        #   → 注册 scope:'/' → SecurityError → **SW 完全没注册**
        if f.name == "sw.js":
            self.send_header("Service-Worker-allowed", "/")
        self.end_headers()
        self.wfile.write(data)

    # ── GET ──
    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        q = urllib.parse.parse_qs(parsed.query)
        try:
            # ══ 会话鉴权（登录后 → 服务端权威 tenant）══
            _sess = self._session()
            if _sess:
                self._apply_auth(_sess, q, {})

            if path == "/api/auth/session":
                return self._json(self._session_payload(_sess))
            if path == "/api/auth/accounts":
                return self._json(self._accounts_payload())
            if path == "/api/auth/methods":
                return self._json(self._auth_methods_payload())
            # ⭐ 轮子市场（商家端**只读**）
            # ⛔ **只返回已上架的轮子**（草稿/测试中/已下线商家看不到）
            # ⛔ **没有任何写接口** → 商家无法创建/编辑/编排工作流
            if path == "/api/workflows":
                return self._json(self._workflow_market_payload(q))
            if path == "/api/workflows/preview":
                return self._json(self._workflow_preview_payload(q))
            if path == "/api/auth/wechat/qrcode":
                return self._json(self._wechat_qrcode_payload())
            if path == "/api/auth/wechat/poll":
                return self._json(self._wechat_poll_payload(q))
            # ⭐ 本地模拟授权页（未接入微信开放平台时的自测通道）
            if path == "/static/wechat_mock.html":
                return self._wechat_mock_page(q)
            if path == "/api/health":
                return self._json({
                    "ok": True, "uptime": round(time.time() - PLATFORM.started_at, 1),
                    "agents": len(PLATFORM.agents), "capabilities": len(PLATFORM.caps),
                })

            if path == "/api/agents":
                return self._json({"agents": PLATFORM.agents.cards()})

            if path.startswith("/api/agents/"):
                aid = path.split("/")[3]
                card = PLATFORM.agents.get(aid)
                if not card:
                    return self._json({"error": "智能体不存在"}, 404)
                d = card.to_dict()
                # 附上每步的能力卡（前端展示用）
                d["steps_detail"] = [
                    {"step": s.id, "title": s.title,
                     "capability": PLATFORM.caps.get(s.capability).card()
                     if PLATFORM.caps.get(s.capability) else None}
                    for s in card.pipeline
                ]
                return self._json(d)

            if path == "/api/capabilities":
                return self._json({"capabilities": PLATFORM.caps.cards(),
                                   "by_category": PLATFORM.caps.by_category()})

            if path == "/api/gates":
                return self._json({"gates": PLATFORM.gates.cards()})

            if path == "/api/runs":
                tenant = (q.get("tenant") or ["default"])[0]
                aid = (q.get("agent") or [""])[0]
                lim = int((q.get("limit") or ["30"])[0])
                return self._json({"runs": PLATFORM.ledger.list_runs(
                    tenant=tenant, agent_id=aid, limit=lim)})

            if path.startswith("/api/runs/"):
                rid = path.split("/")[3]
                tenant = (q.get("tenant") or ["default"])[0]
                r = PLATFORM.ledger.get_run(rid, tenant)
                if not r:
                    return self._json({"error": "运行记录不存在"}, 404)
                return self._json(r)

            if path == "/api/artifacts":
                tenant = (q.get("tenant") or ["default"])[0]
                return self._json({"artifacts": PLATFORM.ledger.list_artifacts(
                    tenant=tenant)})

            if path == "/api/knowledge/docs":
                tenant = (q.get("tenant") or ["default"])[0]
                cat = (q.get("category") or [""])[0]
                return self._json({"docs": PLATFORM.ledger.list_docs(
                    tenant=tenant, category=cat)})

            if path == "/api/knowledge/scores":
                tenant = (q.get("tenant") or ["default"])[0]
                return self._json({"scores": PLATFORM.ledger.score_dimensions(
                    tenant=tenant)})

            if path == "/api/settings":
                return self._json(_settings_payload())

            # ══ 问答层（封闭式智能体入口）══
            if path == "/api/services":
                # 商家看到的「已支持的全部服务项目列表」
                return self._json({
                    "groups": PLATFORM.catalog.grouped(),
                    "services": PLATFORM.catalog.public_list(),
                    "count": len(PLATFORM.catalog.all()),
                })

            if path == "/api/chat/context":
                # 问答的会话上下文（供前端恢复多轮状态）
                sid = (q.get("session_id") or [""])[0]
                tenant = (q.get("tenant") or ["default"])[0]
                st = PLATFORM.demand_pool.load_session(sid, tenant)
                return self._json({"session_id": sid, "state": st})

            if path == "/api/model/status":
                tenant = (q.get("tenant") or ["default"])[0]
                return self._json({
                    "status": PLATFORM.gateway.status(tenant),
                    "usage": PLATFORM.gateway.usage(tenant=tenant),
                    "configs": PLATFORM.gateway.store.list_all(),
                })

            if path == "/api/unknown-demands":
                # 平台方看：商家要过但平台还没做的功能
                tenant = (q.get("tenant") or [""])[0]
                status = (q.get("status") or [""])[0]
                lim = int((q.get("limit") or ["100"])[0])
                min_hits = int((q.get("min_hits") or ["0"])[0])
                return self._json({
                    "demands": PLATFORM.demand_pool.list(
                        tenant=tenant, status=status, limit=lim,
                        min_hits=min_hits),
                    "stats": PLATFORM.demand_pool.stats(tenant=tenant),
                })

            if path == "/api/catalog/raw":
                # 平台方看：服务目录原始数据（改目录用）
                return self._json({
                    "items": [i.to_public() for i in PLATFORM.catalog.all()],
                    "path": str(PLATFORM.catalog.path),
                })

            # ══ 遥测（本地监控终端用）══
            if path == "/api/telemetry/recent":
                qs = urllib.parse.parse_qs(parsed.query)
                limit = int((qs.get("limit") or ["80"])[0])
                kind = (qs.get("kind") or [""])[0]
                return self._json({"events": PLATFORM.telemetry.recent(
                    limit=limit, kind=kind)})

            if path == "/api/telemetry/feedback":
                qs = urllib.parse.parse_qs(parsed.query)
                limit = int((qs.get("limit") or ["50"])[0])
                return self._json({"feedback": PLATFORM.telemetry.list_feedback(
                    limit=limit)})

            if path == "/api/telemetry/stats":
                qs = urllib.parse.parse_qs(parsed.query)
                hours = int((qs.get("hours") or ["24"])[0])
                return self._json(PLATFORM.telemetry.stats(hours))

            if path == "/api/telemetry/alerts":
                qs = urllib.parse.parse_qs(parsed.query)
                win = int((qs.get("window") or ["30"])[0])
                return self._json({"alerts": PLATFORM.telemetry.alerts(win)})

            if path == "/api/telemetry/export":
                qs = urllib.parse.parse_qs(parsed.query)
                tenant = (qs.get("tenant") or [""])[0]
                pkg = PLATFORM.telemetry.export_package(tenant)
                # ⭐ **写到桌面**（商家能直接找到、能微信发出去）
                #   只返回 JSON 的话商家还得自己想办法存文件
                if (qs.get("save") or ["1"])[0] not in ("0", "false"):
                    try:
                        import time as _t
                        desktop = Path.home() / "Desktop"
                        desktop.mkdir(parents=True, exist_ok=True)
                        fn = desktop / f"使用记录_{_t.strftime('%Y%m%d_%H%M')}.json"
                        fn.write_text(json.dumps(pkg, ensure_ascii=False, indent=1),
                                      encoding="utf-8")
                        pkg["saved_to"] = str(fn)
                    except Exception as e:
                        pkg["saved_to"] = ""
                        pkg["save_error"] = str(e)
                return self._json(pkg)

            # ══ 商业化接口 ══
            if path == "/api/billing/subscription":
                return self._json(PLATFORM.entitlement.snapshot(
                    (q.get("tenant") or ["default"])[0]))

            if path == "/api/billing/plans":
                from entitlements import PLANS
                return self._json({"plans": [
                    {"id": k, "name": v["name"], "summary": v["summary"],
                     "price_hint": v.get("price_hint", ""),
                     "features": v["features"]}
                    for k, v in PLANS.items()]})

            if path == "/api/packs":
                # ⭐ 行业包目录（前端 GET）—— 兼容既有前端契约
                from pack_mount import get_mount
                pm = get_mount()
                tenant = urllib.parse.parse_qs(
                    parsed.query).get("tenant", ["default"])[0]
                packs = pm.list_packs(tenant)
                owned = {p["id"]: True for p in packs
                         if p.get("bound_to_me")}
                catalog = []
                for p in packs:
                    catalog.append({
                        "id": p["id"], "name": p["name"], "icon": p["icon"],
                        "summary": p["summary"], "version": p["version"],
                        "provides": p["provides"], "demo": p["demo"],
                        "state": p["state"],
                        "bound_to_me": p.get("bound_to_me", False),
                        "price_hint": "基础版免费" if not p.get("requires")
                                      else "需开通对应套餐",
                        "tags": p["provides"][:4],
                        "detail": p["summary"],
                    })
                return self._json({"owned": owned, "catalog": catalog})

            if path == "/api/plugins":
                return self._json(PLATFORM.plugins.snapshot())

            if path == "/api/packs":
                return self._json(PLATFORM.packs.snapshot())

            if path == "/api/openapi/keys":
                tenant = (q.get("tenant") or ["default"])[0]
                return self._json({
                    "keys": PLATFORM.api_keys.list(tenant),
                    "calls_today": PLATFORM.api_keys.calls_today(tenant),
                    "usage": PLATFORM.api_keys.usage_by_day(tenant),
                    "quota_day": PLATFORM.entitlement.limit(
                        "quota.api_calls_day", tenant),
                })

            if path == "/api/openapi/webhooks":
                tenant = (q.get("tenant") or ["default"])[0]
                return self._json({"webhooks": PLATFORM.webhooks.list(tenant)})

            if path == "/api/openapi/spec":
                return self._json(_openapi_spec())

            if path == "/api/artifacts/file":
                # ⛔ 只允许读平台自己的产物目录（防目录穿越）
                raw = (q.get("path") or [""])[0]
                if not raw:
                    return self._json({"error": "缺 path"}, 400)
                gen_root = (ROOT / "07_知识库" / "generated").resolve()
                try:
                    f = Path(raw).resolve()
                    f.relative_to(gen_root)
                except Exception:
                    return self._json({"error": "非法路径"}, 400)
                if not f.is_file():
                    return self._json({"error": "文件不存在"}, 404)
                data = f.read_bytes()
                ctype = mimetypes.guess_type(str(f))[0] or "image/png"
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                # ⛔⛔⛔ **静态资源不能长缓存**（2026-11-24 实测踩到）
                #    原来 max-age=3600 → 改完 app.js/index.html 后
                #    浏览器还在用旧版 → 报「Cannot set properties of null」
                #    → 明明元素存在，却说找不到（幽灵 bug，卡了很久）
                #    → 开发期必须 no-store；商家端也能「更新即生效」
                # ⭐ PWA：service worker 与 manifest 不能 no-store
                #   → SW 自己管缓存；manifest 要能被浏览器读到
                # ⛔⛔⛔ **只发一次 Cache-Control**（2026-11-26 实测踩到）
                #   原来 if/else 各发一次 → 响应头出现两个 Cache-Control
                #   → 浏览器解析异常 → **Service-Worker-Allowed 头被丢弃**
                #   → SW 注册 SecurityError → PWA 离线/预缓存全失效
                if f.name in ("sw.js", "manifest.webmanifest"):
                    self.send_header("Cache-Control", "no-cache")
                else:
                    self.send_header("Cache-Control", "no-store, must-revalidate")
                # ⭐⭐⭐ **Service-Worker-Allowed: /**（2026-11-26 实测踩到）
                #   SW 脚本在 /static/sw.js → 默认最大 scope 是 /static/
                #   → 注册 scope:'/' → SecurityError → **SW 完全没注册**
                #   → PWA 的离线提示 / 版本预缓存全部失效
                #   → 加这个头 → 允许 SW 接管整个站点
                if f.name == "sw.js":
                    self.send_header("Service-Worker-allowed", "/")
                self.end_headers()
                self.wfile.write(data)
                return

            if path == "/api/stats":
                tenant = (q.get("tenant") or ["default"])[0]
                return self._json(PLATFORM.ledger.stats(tenant=tenant))

            if path.startswith("/api/"):
                return self._json({"error": "未知接口"}, 404)

            # 静态文件（/static/* → 06_中控面板）
            if path.startswith("/static/"):
                return self._static(path[len("/static/"):])
            return self._static(path)
        except Exception as e:
            traceback.print_exc()
            return self._json({"error": f"{type(e).__name__}: {e}"}, 500)

    # ── POST ──
    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        body = self._body()
        try:
            # ══ 登录 / 登出（不走鉴权覆盖）══
            if path == "/api/auth/login":
                return self._json(self._login_payload(body))
            if path == "/api/auth/logout":
                return self._json(self._logout_payload())
            # ⭐ 轮子需求上报（商家端唯一可写的轮子相关接口）
            if path == "/api/workflows/demand":
                return self._json(self._workflow_demand_payload(body))
            # ══ 扩展登录（手机号验证码 / 微信授权）══
            if path == "/api/auth/sms_send":
                return self._json(self._sms_send_payload(body))
            if path == "/api/auth/sms_verify":
                return self._json(self._sms_verify_payload(body))
            if path == "/api/auth/wechat/oauth":
                return self._json(self._wechat_oauth_payload(body))

            # ══ 会话鉴权（登录后 → 服务端权威 tenant）══
            _sess = self._session()
            if _sess:
                self._apply_auth(_sess, {}, body)

            if path.startswith("/api/agents/") and path.endswith("/run"):
                aid = path.split("/")[3]
                tenant = body.get("tenant") or "default"
                inputs = body.get("inputs") or {}
                rec = PLATFORM.orch.run(aid, inputs, tenant=tenant)
                return self._json(rec.to_dict())

            # ══ 问答（封闭式智能体主入口）══
            # ══ 设备身份 → 权威 tenant（2026-11-26 PWA 双端互通）══
            #  ⛔ 之前 tenant 只存浏览器 localStorage
            #     → PC 与手机是两个浏览器 → 数据**不共享**（双端同步做不到）
            #     → 换浏览器/清缓存 → tenant 变 → 数据"丢了"
            #     → 客户端自报 tenant → 可伪造（租户越权风险）
            #  ✅ 服务端持有权威绑定 → 前端只拿不算
            if path == "/api/identity/resolve":
                from device_identity import resolve_tenant
                # ⛔⛔⛔ **必须复用 do_POST 开头已读好的 body**（2026-11-26 实测踩到）
                #   原来又调了一次 self._body() → 第二次读 rfile
                #   → 阻塞等更多数据 → **请求挂死 60 秒**（curl HTTP 000）
                r = resolve_tenant(
                    device=str(body.get("device") or ""),
                    requested=str(body.get("requested_tenant") or ""),
                    auth_code=str(body.get("auth_code") or ""),
                )
                return self._json({
                    "ok": True,
                    "tenant": r["tenant"],
                    "bound": r.get("bound", False),
                    "created": r.get("created", False),
                    "reason": r.get("reason", ""),
                    "tenant_name": r.get("tenant_name", ""),
                    # ⭐ 架构边界（前端展示用）
                    "offline_business": False,
                    "note": "PC 与移动端共用同一份后端数据（同一后端即互通）",
                })

            if path == "/api/packs/showcase":
                # ⭐ **行业包专属视图**（预览 · 选购）
                #   free 档直接拦截；基础付费档才能叠加购买
                from pack_showcase import get_showcase
                sc = get_showcase()
                action = body.get("action") or ""
                tenant = body.get("tenant") or "default"
                try:
                    if action == "market":
                        return self._json(sc.market(tenant))
                    if action == "detail":
                        r = sc.detail(body.get("pack_id") or "", tenant)
                        if not r.get("ok"):
                            return self._json(r, 404)
                        return self._json(r)
                    if action == "buy":
                        r = sc.buy(body.get("pack_id") or "", tenant,
                                    trial=bool(body.get("trial")))
                        if not r.get("ok"):
                            code = 403 if r.get("need_upgrade") else 400
                            # ⭐ 付费墙埋点（HTTP 层，2026-11-25）
                            if code == 403:
                                try:
                                    from paywall_log import log_paywall_http
                                    log_paywall_http(
                                        tenant, "feat.industry_pack",
                                        "server",
                                        detail=str(r.get("error"))[:200],
                                        status=403)
                                except Exception:
                                    pass
                            return self._json(r, code)
                        return self._json(r)
                    return self._json({"error": "未知 action"})
                except Exception as e:
                    return self._json({"error": f"{type(e).__name__}: {e}"},
                                      400)

            if path == "/api/themes":
                # ⭐ **主题皮肤体系**
                #   解锁 = 订阅对应行业包；切换 = 服务端判定（fail-closed）
                from themes import get_theme_manager
                from subscription import get_subscription_manager
                tm = get_theme_manager()
                sm = get_subscription_manager()
                action = body.get("action") or ""
                tenant = body.get("tenant") or "default"
                try:
                    if action == "list":
                        r = tm.list_for_tenant(tenant, sm)
                        # ⭐ 行业包主色（主题B 的 --accent 跟随行业包）
                        r["accent"] = tm.industry_accent(tenant, sm)
                        return self._json(r)
                    if action == "css":
                        # ⛔ 返回全部主题变量 → 前端切换**不用再请求**（秒切）
                        return self._json(tm.css_for(tenant, sm))
                    if action == "set":
                        r = tm.set_theme(tenant, body.get("theme_key") or "",
                                         sm)
                        if not r.get("ok"):
                            return self._json(r, 403 if r.get("need_upgrade")
                                            else 400)
                        return self._json(r)
                    return self._json({"error": "未知 action"})
                except Exception as e:
                    return self._json({"error": f"{type(e).__name__}: {e}"},
                                      400)

            if path == "/api/subscription":
                # ⭐ **订阅 · 试用 · 内推码**（需求基线第三节）
                from subscription import get_subscription_manager
                sm = get_subscription_manager()
                action = body.get("action") or ""
                tenant = body.get("tenant") or "default"
                try:
                    if action == "pricing":
                        return self._json(sm.pricing())
                    if action == "my":
                        sub = sm.get(tenant)
                        return self._json({"subscription": sub.to_dict(),
                                           "quote": sm.quote(tenant)})
                    if action == "subscribe":
                        r = sm.subscribe(tenant,
                                         body.get("plan") or "basic",
                                         trial=bool(body.get("trial")))
                        if not r.get("ok"):
                            return self._json(r, 400)
                        return self._json(r)
                    if action == "subscribe_pack":
                        r = sm.subscribe_pack(tenant,
                                              body.get("pack_id") or "",
                                              trial=bool(body.get("trial")))
                        if not r.get("ok"):
                            return self._json(r, 400)
                        return self._json(r)
                    if action == "cancel_pack":
                        return self._json(sm.cancel_pack(tenant,
                                                         body.get("pack_id") or ""))
                    if action == "quote":
                        return self._json(sm.quote(tenant,
                                                   body.get("pack_ids") or []))
                    # ── 内推码 ──
                    if action == "issue_code":
                        # ⛔ 平台最高权限方才可签发
                        #   → 这里要求 request 带 platform 授权标记
                        if not body.get("platform_auth"):
                            return self._json({
                                "error": "签发邀请码需要平台方授权",
                                "need_platform_auth": True}, 403)
                        return self._json(sm.issue_code(
                            max_uses=int(body.get("max_uses") or 0),
                            note=body.get("note") or ""))
                    if action == "redeem":
                        r = sm.redeem_invite(tenant,
                                             body.get("code") or "")
                        if not r.get("ok"):
                            return self._json(r, 400)
                        return self._json(r)
                    if action == "list_codes":
                        if not body.get("platform_auth"):
                            return self._json({
                                "error": "查看邀请码需要平台方授权",
                                "need_platform_auth": True}, 403)
                        return self._json({"codes": sm.list_codes()})
                    if action == "revoke_code":
                        if not body.get("platform_auth"):
                            return self._json({
                                "error": "停用邀请码需要平台方授权",
                                "need_platform_auth": True}, 403)
                        return self._json(sm.revoke_code(
                            body.get("code") or ""))
                    return self._json({"error": "未知 action"})
                except Exception as e:
                    return self._json({"error": f"{type(e).__name__}: {e}"},
                                      400)

            if path == "/api/platform/version":
                # ⭐ **PWA 版本清单**（2026-11-26）
                #   → 对齐后端版本单元 + 资源 hash
                #   → 前端静默比对 → 后台预缓存 → 冷启动加载
                from pwa_version import platform_version, prepare_update
                action = body.get("action") or "manifest"
                try:
                    if action == "manifest":
                        return self._json(platform_version())
                    if action == "prepare":
                        # ⭐ 更新前置：业务快照 + 业务目录保护校验
                        r = prepare_update()
                        if not r.get("ok"):
                            return self._json(r, 409)
                        return self._json(r)
                    return self._json({"error": "未知 action"})
                except Exception as e:
                    return self._json({"error": f"{type(e).__name__}: {e}"},
                                      400)

            if path == "/api/version":
                # ⭐ **私有化版本同步**（主线 B ③）
                #   仅提示 / 提示并可下载 / 一键更新（三档）
                #   ⛔ 默认仅提示；一键更新前自动备份，可回滚
                from version_sync import get_version_sync
                vs = get_version_sync()
                action = body.get("action") or ""
                try:
                    if action == "status":
                        return self._json({
                            "installed": vs.installed(),
                            "updates": vs.check_updates()})
                    if action == "policy":
                        if body.get("policy"):
                            r = vs.set_policy(body["policy"])
                            if not r.get("ok"):
                                return self._json(r, 400)
                        return self._json({"policy": vs.policy(),
                                           "allowed": list(
                                               __import__("version_sync")
                                               .SYNC_POLICIES)})
                    if action == "snapshots":
                        # ⭐ **业务库轻量快照**（列表）
                        #   ⛔ db_dir **必须显式指定**（隔离策略不变）
                        from business_snapshot import (list_snapshots, KB
                                                      as _BS_KB)
                        _dir = body.get("db_dir") or ""
                        if not _dir:
                            return self._json(
                                {"error": "必须显式指定 db_dir（隔离策略）"},
                                400)
                        from pathlib import Path as _P
                        _pd = _P(_dir)
                        if not _pd.exists():
                            return self._json(
                                {"error": f"db_dir 不存在：{_dir}"}, 400)
                        return self._json({
                            "ok": True,
                            "snapshots": list_snapshots(),
                            "db_dir": str(_pd)})
                    if action == "snapshot_restore":
                        # ⭐ **从业务快照恢复**
                        #   ⛔ 默认**禁止覆盖** → 必须显式 overwrite=True
                        #   ⛔ db_dir 必须显式指定
                        #   ⛔ 恢复动作写审计
                        from business_snapshot import (restore_snapshot,
                                                      KB as _BS_KB)
                        _dir = body.get("db_dir") or ""
                        if not _dir:
                            return self._json(
                                {"error": "必须显式指定 db_dir（隔离策略）"},
                                400)
                        from pathlib import Path as _P
                        _pd = _P(_dir)
                        if not _pd.exists():
                            return self._json(
                                {"error": f"db_dir 不存在：{_dir}"}, 400)
                        _name = body.get("snapshot") or ""
                        _over = body.get("overwrite") is True
                        r = restore_snapshot(_name, db_dir=_pd,
                                             overwrite=_over)
                        # ⭐ 审计留痕（成功失败都记）
                        try:
                            from mission_control import get_mission_control
                            get_mission_control().audit(
                                "restore_business_snapshot",
                                target=_name,
                                detail=(f"db_dir={_pd} · overwrite={_over} · "
                                        f"ok={r.get('ok')}"))
                        except Exception:
                            pass
                        if not r.get("ok"):
                            code = 400
                            if "已存在，未覆盖" in (r.get("error") or ""):
                                code = 409
                            return self._json(r, code)
                        return self._json(r)
                    if action == "publish":
                        # ⛔ 平台方推远端版本（登记可用清单）
                        r = vs.publish_remote(
                            body.get("unit_key") or "",
                            body.get("version") or "",
                            checksum=body.get("checksum") or "",
                            policy=body.get("policy") or "notify",
                            url=body.get("url") or "",
                            notes=body.get("notes") or "")
                        if not r.get("ok"):
                            return self._json(r, 400)
                        return self._json(r)
                    if action == "update":
                        r = vs.apply_update(
                            body.get("unit_key") or "",
                            body.get("version") or "",
                            source_dir=(Path(body["source_dir"])
                                        if body.get("source_dir") else None))
                        if not r.get("ok"):
                            return self._json(r, 400)
                        return self._json(r)
                    if action == "rollback":
                        r = vs.rollback(body.get("history_id") or "")
                        if not r.get("ok"):
                            return self._json(r, 400)
                        return self._json(r)
                    if action == "history":
                        return self._json({"history": vs.history(
                            body.get("unit_key") or "",
                            int(body.get("limit") or 50))})
                    if action == "build_package":
                        r = vs.build_package(
                            out_path=(Path(body["out_path"])
                                      if body.get("out_path") else None),
                            unit_keys=body.get("unit_keys") or None)
                        if not r.get("ok"):
                            return self._json(r, 400)
                        return self._json(r)
                    if action == "verify_package":
                        return self._json(vs.verify_package(
                            Path(body.get("path") or "")))
                    return self._json({"error": "未知 action"})
                except Exception as e:
                    # ⛔ 失败必须显式报错（不静默）
                    return self._json({"error": f"{type(e).__name__}: {e}"},
                                      400)

            if path == "/api/tasks":
                # ⭐ **做事清单**（待启动 / 执行中 / 已完成 / 异常）
                #   ⛔ 严格租户隔离（只读自己租户）
                from tasklist import get_tasklist
                tl = get_tasklist()
                action = body.get("action") or "list"
                tenant = body.get("tenant") or ""
                try:
                    if action == "detail":
                        r = tl.detail(tenant, body.get("run_id") or "")
                        if not r.get("ok"):
                            return self._json(r, 404)
                        return self._json(r)
                    r = tl.list(tenant, limit=int(body.get("limit") or 200))
                    if not r.get("ok"):
                        return self._json(r, 400)
                    return self._json(r)
                except Exception as e:
                    return self._json({"error": f"{type(e).__name__}: {e}"},
                                      400)

            if path == "/api/base":
                # ⭐ **平台底座**（主线 A3）
                #   会话管理 / 额度看板 / 商家资料 / 素材库 / 快捷指令 / 帮助中心
                from platform_base import get_base_store
                from base_modules import (MerchantProfile, AssetLibrary,
                                          QuickCommands)
                from base_sessions import SessionManager, QuotaBoard
                from help_center import get_help_center
                from platform_base import (BaseStore, PermissionDenied,
                                          NotFound, ValidationError)
                ent = PLATFORM.entitlement
                store = get_base_store(entitlement=ent)
                action = body.get("action") or ""
                tenant = body.get("tenant") or "default"

                try:
                    # ── 会话管理 ──
                    if action == "sessions":
                        sm = SessionManager(entitlement=ent)
                        if body.get("id"):
                            if body.get("op") == "delete":
                                return self._json({"ok":
                                    sm.delete(tenant, body["id"])})
                            return self._json({"session": sm.get(tenant,
                                                                 body["id"])})
                        if body.get("op") == "delete_all":
                            return self._json({"ok": True, "deleted":
                                sm.delete_all(tenant)})
                        return self._json({"sessions": sm.list(tenant),
                                           "stats": sm.stats(tenant)})

                    # ── 额度看板 ──
                    if action == "quota":
                        return self._json(QuotaBoard(ent).board(tenant))

                    # ── 商家资料 ──
                    if action == "profile":
                        mp = MerchantProfile(store, entitlement=ent)
                        if body.get("op") == "save":
                            return self._json({"profile":
                                mp.save(tenant, body.get("data") or {})})
                        if body.get("op") == "clear":
                            return self._json({"ok": mp.clear(tenant)})
                        return self._json({"profile": mp.get(tenant)})

                    # ── 素材库 ──
                    if action == "assets":
                        al = AssetLibrary(store, entitlement=ent)
                        if body.get("op") == "add":
                            return self._json({"asset":
                                al.add(tenant, body.get("data") or {})})
                        if body.get("op") == "update":
                            return self._json({"asset": al.update(
                                tenant, body.get("id") or "",
                                body.get("data") or {})})
                        if body.get("op") == "delete":
                            return self._json({"ok": al.delete(
                                tenant, body.get("id") or "")})
                        if body.get("op") == "use":
                            return self._json({"asset": al.bump_used(
                                tenant, body.get("id") or "")})
                        return self._json({
                            "assets": al.list(tenant,
                                              kind=body.get("kind") or "",
                                              tag=body.get("tag") or ""),
                            "stats": al.stats(tenant)})

                    # ── 快捷指令 ──
                    if action == "quick":
                        qc = QuickCommands(store, entitlement=ent)
                        if body.get("op") == "add":
                            return self._json({"cmd":
                                qc.add(tenant, body.get("data") or {})})
                        if body.get("op") == "update":
                            return self._json({"cmd": qc.update(
                                tenant, body.get("id") or "",
                                body.get("data") or {})})
                        if body.get("op") == "pin":
                            return self._json({"cmd": qc.pin(
                                tenant, body.get("id") or "",
                                bool(body.get("pinned", True)))})
                        if body.get("op") == "delete":
                            return self._json({"ok": qc.delete(
                                tenant, body.get("id") or "")})
                        if body.get("op") == "use":
                            return self._json({"cmd": qc.bump_used(
                                tenant, body.get("id") or "")})
                        return self._json({"commands": qc.list(tenant)})

                    # ── 帮助中心 ──
                    if action == "help":
                        hc = get_help_center()
                        scene = body.get("scene") or ""
                        if scene == "__all__":
                            return self._json({"scenes": hc.all()})
                        return self._json({"help": hc.get(scene),
                                           "scenes": hc.scenes()})

                    return self._json({"error": "未知 action"})
                except (PermissionDenied, NotFound, ValidationError) as e:
                    # ⛔ 权限/校验错误 → 明确状态码（不静默）
                    return self._json({"error": str(e)}, e.code)

            if path == "/api/chat":
                text = str(body.get("text") or body.get("message") or "")
                tenant = body.get("tenant") or "default"
                sid = body.get("session_id") or ""
                ctx = body.get("context") or {}
                # ⛔ run=False 只用于**调试/预览**（只匹配不执行）
                #    默认 True → 商家说一句话就该真的出结果
                run_agent = body.get("run")
                if run_agent is None:
                    run_agent = True
                else:
                    run_agent = bool(run_agent)
                try:
                    r = PLATFORM.chat.chat(text, tenant=tenant,
                                           session_id=sid, context=ctx,
                                           run_agent=run_agent)
                except Exception as e:
                    traceback.print_exc()
                    return self._json({
                        "status": "error",
                        "reply": f"服务出错了（{type(e).__name__}），请再试一次。",
                    }, 500)
                # ⭐ 埋点：问答也要进监控终端（平台方要知道商家在问什么）
                PLATFORM.telemetry.track(
                    "chat", r.status, tenant=tenant,
                    ok=(r.status not in ("error",)),
                    detail=(r.route.get("reason") or r.reply)[:200],
                    meta={"method": r.route.get("method", ""),
                          "service": (r.service or {}).get("id", "")})
                # ⛔⛔⛔ **商家端只给最终业务结果**（2026-11-27 决策层裁决）
                #   → 分支决策 / 内部路由过程 / 审计日志 **不下发商家端**
                #   → 内部数据落库原样保留，管理员后台照常可查
                #   → 过滤规则单一事实源：merchant_visibility.py
                _d = r.to_dict()
                _d["provenance"] = merchant_provenance(_d.get("provenance") or {})
                return self._json(_d)

            if path == "/api/model/config":
                # 平台方配置某租户用哪个模型（共享套餐 / 私有化）
                tenant = body.get("tenant") or "default"
                cur = PLATFORM.gateway.store.get(tenant)
                mode = body.get("mode") or cur.mode
                if mode not in ("shared", "private"):
                    return self._json({"error": "mode 必须是 shared 或 private"}, 400)
                cur.tenant = tenant
                cur.mode = mode
                if mode == "private":
                    # 私有化：商家自己的接口
                    cur.base_url = str(body.get("base_url") or cur.base_url)
                    cur.api_key = str(body.get("api_key") or cur.api_key)
                    cur.model = str(body.get("model") or cur.model)
                    cur.provider = str(body.get("provider") or
                                      cur.provider or "openai_compatible")
                else:
                    # ⛔ 切回共享：清掉私有配置，避免误用别人的 key
                    cur.base_url = ""
                    cur.api_key = ""
                    cur.model = ""
                    cur.provider = ""
                if "temperature" in body:
                    try:
                        cur.temperature = float(body["temperature"])
                    except (TypeError, ValueError):
                        pass
                if "enabled" in body:
                    cur.enabled = bool(body["enabled"])
                PLATFORM.gateway.store.save(cur)
                return self._json({"ok": True, "config": cur.to_public(),
                                   "status": PLATFORM.gateway.status(tenant)})

            if path == "/api/tenant/freeze":
                # ⛔ 冻结/解冻（平台方操作：欠费/违规/风控/迁移中）
                tenant = body.get("tenant") or "default"
                if body.get("frozen"):
                    r = PLATFORM.entitlement.freeze(
                        tenant, reason=body.get("reason") or "")
                else:
                    r = PLATFORM.entitlement.unfreeze(tenant)
                PLATFORM.telemetry.track("admin", "freeze" if body.get("frozen")
                                         else "unfreeze", tenant=tenant,
                                         detail=str(body.get("reason") or "")[:200])
                return self._json(r)

            if path == "/api/tenant/quota":
                # 额度监控：共享套餐的消耗与余量
                tenant = body.get("tenant") or "default"
                snap = PLATFORM.entitlement.snapshot(tenant)
                usage = PLATFORM.gateway.usage(tenant=tenant)
                return self._json({
                    "tenant": tenant,
                    "frozen": PLATFORM.entitlement.is_frozen(tenant),
                    "plan": snap.get("plan"),
                    "quotas": snap.get("quotas"),
                    "model_usage": usage,
                })

            if path == "/api/templates/presets":
                # ⭐ 受限编辑器的**预置模板池**（白名单）
                #   商家只能从这里选 → 不能自定义 prompt
                from merchant_templates import PRESET_TEMPLATES
                return self._json({
                    "presets": [
                        {"key": k,
                         "name": v["name"],
                         "desc": v["desc"],
                         "fields": v["fields"]}
                        for k, v in PRESET_TEMPLATES.items()
                    ],
                    "note": "商家只能从预置模板中选，"
                            "字段为下拉或短文本，"
                            "不支持自定义 prompt（封闭底线）"})

            if path == "/api/templates":
                # 商家自定义模板 CRUD
                from merchant_templates import (get_store,
                                                TemplateValidationError)
                store = get_store()
                tenant = body.get("tenant") or "default"
                action = body.get("action") or ""
                try:
                    if action == "create":
                        return self._json(store.create(
                            tenant,
                            body.get("name") or "",
                            body.get("template_key") or "",
                            body.get("fields") or {}))
                    if action == "update":
                        return self._json(store.update(
                            body.get("id") or "", tenant,
                            name=body.get("name") or "",
                            fields=body.get("fields"),
                            enabled=body.get("enabled")))
                    if action == "delete":
                        return self._json({
                            "ok": store.delete(body.get("id") or "", tenant)})
                    if action == "render":
                        # 预览渲染（不落库）
                        from merchant_templates import render_template
                        tmpl = store.active_for(
                            tenant, body.get("template_key") or "")
                        if tmpl is None:
                            return self._json({
                                "ok": False,
                                "error": "该商家没有启用这个模板"})
                        return self._json({
                            "ok": True,
                            "text": render_template(
                                tmpl["template_key"], tmpl["fields"],
                                body.get("extra") or {})})
                    can_edit, why = store._can_edit(tenant)
                    return self._json({"templates": store.list(tenant),
                                       "can_edit": can_edit,
                                       "edit_hint": why})
                except TemplateValidationError as e:
                    # ⛔ 权益不足 → 403（前端可引导升级）
                    msg = str(e)
                    code = 403 if ("档位" in msg or "上限" in msg) else 400
                    # ⭐ 付费墙埋点（HTTP 层，2026-11-25）
                    if code == 403:
                        try:
                            from paywall_log import log_paywall_http
                            log_paywall_http(
                                body.get("tenant") or "default",
                                "feat.template_editor", "server",
                                detail=msg[:200], status=403)
                        except Exception:
                            pass
                    return self._json({"ok": False, "error": msg,
                                       "need_upgrade": code == 403}, code)

            if path == "/api/packs/own":
                # ⭐ 购买并启用行业包（既有前端契约）
                from pack_mount import get_mount
                pm = get_mount()
                tenant = body.get("tenant") or "default"
                pid = body.get("pack_id") or ""
                action = body.get("action") or "own"
                if action == "unown":
                    return self._json(pm.unbind(pid, tenant))
                r = pm.bind(pid, tenant, entitlement=PLATFORM.entitlement)
                if r.get("need_upgrade"):
                    # ⭐ 付费墙埋点（HTTP 层，2026-11-25）
                    try:
                        from paywall_log import log_paywall_http
                        log_paywall_http(tenant, r.get("requires") or "",
                                         "server",
                                         detail=str(r.get("error"))[:200],
                                         status=403)
                    except Exception:
                        pass
                    return self._json({"error": r.get("error"),
                                       "need_upgrade": True,
                                       "requires": r.get("requires")}, 403)
                if not r.get("ok"):
                    return self._json({"error": r.get("error")}, 400)
                return self._json({"ok": True, "pack_id": pid,
                                   "pack": r.get("pack")})

            if path == "/api/packs":
                # ⭐ **行业包挂载体系**（主线 A4）
                #   包启停 / 绑定租户 / 推荐技能与模板
                from pack_mount import get_mount
                pm = get_mount()
                action = body.get("action") or ""
                tenant = body.get("tenant") or "default"
                if action == "list":
                    return self._json({"packs": pm.list_packs(tenant)})
                if action == "bind":
                    r = pm.bind(body.get("pack_id") or "", tenant,
                                entitlement=PLATFORM.entitlement)
                    code = 403 if r.get("need_upgrade") else 200
                    return self._json(r, code)
                if action == "unbind":
                    return self._json(pm.unbind(
                        body.get("pack_id") or "", tenant))
                if action == "recommend":
                    return self._json(pm.recommendations(
                        body.get("pack_id") or "", tenant))
                if action == "set_recommendation":
                    return self._json(pm.set_recommendation(
                        body.get("pack_id") or "", body.get("kind") or "",
                        body.get("ref_id") or "",
                        int(body.get("sort_order") or 100)))
                if action == "stats":
                    return self._json(pm.stats())
                if action == "set_enabled":
                    # ⛔ 平台侧下线包（运营权限）
                    return self._json(pm.set_pack_enabled(
                        body.get("pack_id") or "",
                        bool(body.get("enabled", True))))
                return self._json({"error": "未知 action"})

            if path == "/api/data/lifecycle":
                # ⭐ **数据生命周期**（P2② 导出 / 注销 / 迁移）
                from data_lifecycle import get_lifecycle
                dl = get_lifecycle()
                action = body.get("action") or ""
                tenant = body.get("tenant") or "default"
                if action == "export":
                    r = dl.export(tenant)
                    # ⭐ 落到桌面（商家能直接找到文件）——与「使用记录」导出一致
                    try:
                        import shutil
                        from pathlib import Path as _P
                        desktop = _P.home() / "Desktop"
                        if desktop.exists():
                            stamp = time.strftime("%Y%m%d_%H%M%S")
                            dst = desktop / f"我的数据_{tenant}_{stamp}.zip"
                            shutil.copy2(r.path, dst)
                            r.path = str(dst)
                    except Exception:
                        pass      # ⛔ 落盘失败不影响导出本身
                    return self._json(r.to_dict())
                if action == "verify":
                    # ⛔ 路径容错：Windows 绝对路径含反斜杠
                    #    → 手拼 JSON 时 \U 可能被当成转义序列 → 解析失败
                    #    → 兜底：原样 / 去引号 / 反斜杠转正斜杠
                    pth = str(body.get("path") or "").strip().strip('"')
                    for cand in (pth, pth.replace("\\", "/")):
                        if not cand:
                            continue
                        try:
                            if Path(cand).exists():
                                return self._json(dl.verify_export(Path(cand)))
                        except Exception:
                            continue
                    return self._json(dl.verify_export(Path(pth)))
                    return self._json(dl.verify_export(Path(pth)))
                if action == "deactivate":
                    return self._json(dl.deactivate(
                        tenant, reason=body.get("reason") or ""))
                if action == "purge_preview":
                    return self._json(dl.purge_preview(tenant))
                if action == "purge":
                    return self._json(dl.purge(
                        tenant, confirm_token=body.get("confirm_token") or "",
                        backup_first=bool(body.get("backup_first", True))))
                if action == "import":
                    return self._json(dl.import_package(
                        Path(body.get("path") or ""),
                        tenant=body.get("target_tenant") or "",
                        overwrite=bool(body.get("overwrite"))))
                if action == "migrate":
                    return self._json(dl.migrate(
                        tenant, body.get("target_tenant") or ""))
                return self._json({"error": "未知 action"})

            if path == "/api/tools":
                # ⭐ **统一工具调度框架**（平台底座 A2）
                #   → 工具清单 / 插槽视图 / 调用审计
                from tool_dispatch import get_dispatcher
                disp = get_dispatcher(entitlement=PLATFORM.entitlement)
                action = body.get("action") or ""
                if action == "call":
                    # ⛔ 平台方/内部调用工具（商家端不暴露此接口）
                    r = disp.call(body.get("tool") or "",
                                  body.get("request") or {},
                                  tenant=body.get("tenant") or "default",
                                  run_id=body.get("run_id") or "")
                    return self._json(r.to_dict())
                if action == "audit":
                    return self._json({
                        "audit": disp.tool_audit(
                            tenant=body.get("tenant") or "",
                            limit=int(body.get("limit") or 100),
                            tool=body.get("tool") or ""),
                        "stats": disp.tool_stats(
                            tenant=body.get("tenant") or ""),
                    })
                if action == "reset_circuit":
                    return self._json({
                        "ok": disp.reset_circuit(body.get("tool") or "")})
                return self._json({
                    "tools": disp.list_tools(),
                    "slots": disp.list_slots(),
                })

            if path == "/api/ops/skill-heat":
                # ⭐ **技能热度看板**（P1）
                from ops_stats import OpsStats
                st = OpsStats()
                days = int(body.get("days") or 30)
                tenant = body.get("tenant") or ""
                # ⭐ 回填历史记录的 service_id（P1 上线前的记录没这字段）
                if body.get("action") == "backfill":
                    return self._json(st.backfill_service_ids())
                return self._json({
                    "by_agent": st.skill_heat(days=days, tenant=tenant),
                    "by_service": st.skill_heat_by_service(days=days,
                                                          tenant=tenant),
                    "dead_skills": st.dead_skills(days=days),
                })

            if path == "/api/ops/notify-demand":
                # ⭐ **需求回通知**（P1）
                #   → 生成待回告清单
                #   → push=True 时推到**平台内部飞书群**（绝不触达商家）
                #   → action=mark 回访后标记已回告
                from ops_stats import OpsStats
                st = OpsStats()
                action = body.get("action") or ""
                if action == "mark":
                    ok = st.mark_notified(body.get("demand_id") or "",
                                          note=body.get("note") or "")
                    return self._json({"ok": ok})
                if action == "push_feishu":
                    # ⛔⛔⛔ **只推平台内部飞书**（验收确认）
                    #    → 不接受任何"推给商家"的参数
                    r = st.push_to_feishu(
                        title=body.get("title") or "需求回告清单")
                    # ⛔ 投递失败**不阻断**（返回清单，运营方自己看）
                    return self._json({
                        "ok": bool(r.get("ok")),
                        "pushed": bool(r.get("ok")),
                        "skipped": bool(r.get("skipped")),
                        "error": r.get("error", ""),
                        "count": r.get("count", 0),
                        "notifiable": st.notifiable_demands(),
                        "target": "平台内部飞书群（不触达商家）"})
                return self._json({
                    "notifiable": st.notifiable_demands(
                        service_ids=body.get("service_ids") or None,
                        tenant=body.get("tenant") or "")})

            if path == "/api/skills/states":
                # 中台：技能开关 / 排序
                if body.get("action") == "set":
                    r = PLATFORM.skill_lib.set_state(
                        body.get("service_id") or "",
                        enabled=bool(body.get("enabled", True)),
                        sort_order=body.get("sort_order"),
                        category=body.get("category") or "",
                        pack=body.get("pack") or "")
                    PLATFORM.catalog.apply_skill_states()
                    return self._json(r)
                return self._json({
                    "states": PLATFORM.skill_lib.all_states(),
                    "applied": PLATFORM.catalog.apply_skill_states(),
                })

            if path == "/api/skills/synonyms":
                # 中台：同义词库
                if body.get("action") == "add":
                    return self._json(PLATFORM.skill_lib.add_synonym(
                        body.get("synonym") or "", body.get("target") or "",
                        source=body.get("source") or "manual"))
                if body.get("action") == "remove":
                    return self._json({
                        "ok": PLATFORM.skill_lib.remove_synonym(
                            body.get("synonym") or "", body.get("target") or "")})
                return self._json({"synonyms": PLATFORM.skill_lib.list_synonyms()})

            if path == "/api/skills/suggestions":
                # 中台：同义词反哺池（待审核）
                if body.get("action") == "approve":
                    return self._json(
                        PLATFORM.skill_lib.approve_suggestion(
                            body.get("id") or ""))
                if body.get("action") == "reject":
                    return self._json({
                        "ok": PLATFORM.skill_lib.reject_suggestion(
                            body.get("id") or "")})
                return self._json({
                    "suggestions": PLATFORM.skill_lib.list_suggestions(
                        body.get("status") or "pending",
                        body.get("tenant") or "")})

            if path == "/api/demands/scored":
                # ⭐ 需求打分（客户等级 × 频次 × 行业标签）
                tenant = body.get("tenant") or ""
                if body.get("action") == "set_level":
                    ok = PLATFORM.demand_pool.set_level(
                        body.get("id") or "", body.get("level") or "",
                        tenant=tenant)
                    return self._json({"ok": ok})
                if body.get("action") == "set_tags":
                    ok = PLATFORM.demand_pool.set_tags(
                        body.get("id") or "", body.get("tags") or [])
                    return self._json({"ok": ok})
                return self._json({
                    "scored": PLATFORM.demand_pool.score_demands(tenant)})

            if path == "/api/tenant/migration-readiness":
                # ⛔⛔⛔ **只提醒，绝不自动迁移**（验收裁决 4）
                #    迁移动作必须人工调 /api/tenant/migrate
                r = PLATFORM.entitlement.migration_readiness()
                PLATFORM.telemetry.track(
                    "admin", "migration_check", tenant="platform",
                    detail=r.get("message", "")[:200])
                return self._json(r)

            if path == "/api/knowledge/versions":
                # 知识库版本历史（裁决 2）
                tenant = body.get("tenant") or "default"
                category = body.get("category") or ""
                key = body.get("key") or ""
                if category and key:
                    return self._json({
                        "versions": PLATFORM.ledger.list_versions(
                            category, key, tenant),
                    })
                return self._json({
                    "changes": PLATFORM.ledger.list_changes(
                        tenant, int(body.get("limit") or 100)),
                })

            if path == "/api/knowledge/rollback":
                # ⛔ 回滚到指定历史版本（裁决 2）
                tenant = body.get("tenant") or "default"
                ok = PLATFORM.ledger.rollback_doc(
                    body.get("category") or "", body.get("key") or "",
                    int(body.get("version") or 0), tenant=tenant,
                    actor=body.get("actor") or "merchant")
                return self._json({"ok": ok})

            if path == "/api/export/verify":
                # ⛔ 导出包完整性校验（裁决 3 · 弱信任）
                pkg = body.get("package") or {}
                return self._json(PLATFORM.telemetry.verify_package(pkg))

            if path == "/api/plugins/install":
                # ⛔ 自定义插件安装已下线（裁决 1）
                return self._json({
                    "ok": False,
                    "error": "自定义插件加载已在首发版本下线（安全裁决）。"
                             "内置能力包不受影响。",
                }, 403)

            if path == "/api/tenant/migrate":
                # ⛔ 迁移演练：shared → private
                #    **不切档、不改数据**，只做一次"能不能通"的验证
                tenant = body.get("tenant") or "default"
                dry = body.get("dry_run", True)
                target = {
                    "base_url": body.get("base_url") or "",
                    "api_key": body.get("api_key") or "",
                    "model": body.get("model") or "",
                }
                if dry:
                    # 只验证参数完整性（不打真网络）
                    missing = [k for k, v in target.items() if not v]
                    return self._json({
                        "ok": not missing,
                        "dry_run": True,
                        "missing": missing,
                        "current_mode": PLATFORM.gateway.store.get(tenant).mode,
                        "hint": ("参数齐了 → 再发一次 dry_run=false 才会真正切换"
                                 if not missing else "补齐参数后再试"),
                    })
                # 真迁移
                cur = PLATFORM.gateway.store.get(tenant)
                # ⛔⛔⛔ **备份的必须是「迁移前」的真实状态**
                #    ⛔⛔⛔ 但这里有个坑：连续迁移时 prev 可能已经是 private
                #    → 回退到 private → **商家的私钥留在盘上** + mode 仍是 private
                #    → 商家以为"迁移失败已回到共享"，实际还在烧自己的额度
                #    → 验收实测发现（2026-11-24）
                #    → 修法：**回退目标固定为 shared**（迁移失败的语义就是"没迁成"）
                #    → 且回退时**必须清空私有 key**（不留残留）
                prev = {"mode": "shared", "base_url": "",
                        "api_key": "", "model": "",
                        "provider": ""}
                cur.mode = "private"
                cur.base_url = target["base_url"]
                cur.api_key = target["api_key"]
                cur.model = target["model"]
                cur.provider = body.get("provider") or "openai_compatible"
                PLATFORM.gateway.store.save(cur)
                # 立刻验证
                try:
                    r = PLATFORM.gateway.chat(
                        tenant, "只回复两个字：可用",
                        "连通性测试", purpose="migrate_check",
                        max_tokens=32)
                    ok = True
                    err = ""
                except Exception as e:
                    ok = False
                    err = f"{type(e).__name__}: {e}"
                    # ⛔⛔⛔ **迁移失败必须自动回退到 shared**（不能把商家卡在半路）
                    #    ⛔ 且**必须清空私有 key** —— 否则私钥残留盘上
                    cur.mode = "shared"
                    cur.base_url = ""
                    cur.api_key = ""
                    cur.model = ""
                    cur.provider = ""
                    PLATFORM.gateway.store.save(cur)
                return self._json({
                    "ok": ok, "tenant": tenant, "mode": cur.mode,
                    "error": err,
                    "rolled_back": (not ok),
                    # ⛔ 回退后 mode 必须是 shared，且 key 已清空
                    "key_cleared": (not cur.api_key),
                    "backup": {"mode": "shared", "model": "(平台默认)"},
                })

            if path == "/api/unknown-demands/status":
                did = body.get("id") or ""
                st = body.get("status") or "new"
                ok = PLATFORM.demand_pool.set_status(did, st)
                return self._json({"ok": ok})

            if path == "/api/services/reload":
                # 改完 service_catalog.yaml → 重新装载（不用重启）
                r1 = PLATFORM.catalog.load()
                r2 = PLATFORM.router.load_prompts()
                return self._json({"ok": bool(r1.get("ok")) and bool(r2.get("ok")),
                                   "catalog": r1, "prompts": r2})

            if path == "/api/agents/reload":
                return self._json(PLATFORM.reload())

            if path.startswith("/api/artifacts/") and path.endswith("/rate"):
                aid = path.split("/")[3]
                tenant = body.get("tenant") or "default"
                rating = 1 if body.get("rating") in (1, True, "good") else 0
                return self._json(PLATFORM.ledger.rate_artifact(
                    aid, rating, tenant=tenant))

            if path == "/api/knowledge/docs":
                tenant = body.get("tenant") or "default"
                did = PLATFORM.ledger.upsert_doc(
                    category=body.get("category") or "product",
                    key=body.get("key") or "",
                    value=body.get("value") or "",
                    tenant=tenant,
                    extra=body.get("extra") or {},
                    source=body.get("source") or "merchant")
                return self._json({"ok": True, "id": did})

            if path == "/api/settings/keys":
                return self._json(_save_keys(body))

            # ══ 遥测上报 ══
            if path == "/api/system/open-folder":
                # ⛔⛔⛔ **只允许打开桌面目录，且文件名前缀必须是「使用记录_」**
                #    这是本地服务（只监听 127.0.0.1），但仍不能做成
                #    「任意路径都能打开」的后门 —— 浏览器里的恶意网页
                #    也能 POST 到 127.0.0.1
                path_in = str(body.get("path") or "")
                desktop = (Path.home() / "Desktop").resolve()
                try:
                    tgt = Path(path_in).resolve()
                    if tgt.parent != desktop or not tgt.name.startswith("使用记录_"):
                        return self._json({"ok": False,
                                            "error": "只允许打开桌面的使用记录文件"}, 400)
                    if tgt.suffix.lower() != ".json":
                        return self._json({"ok": False, "error": "只允许 json"}, 400)
                except Exception as e:
                    return self._json({"ok": False, "error": str(e)}, 400)
                try:
                    os.startfile(str(tgt.parent))  # noqa: S606
                    return self._json({"ok": True})
                except Exception as e:
                    return self._json({"ok": False, "error": str(e)}, 400)

            if path == "/api/telemetry/import":
                pkg = body.get("package") or {}
                n = PLATFORM.telemetry.import_package(
                    pkg, prefix=body.get("prefix") or "")
                return self._json({"ok": True, "imported": n})

            if path == "/api/telemetry/track":
                items = body.get("events") or ([body] if body.get("name") else [])
                n = 0
                for it in items:
                    if not isinstance(it, dict):
                        continue
                    PLATFORM.telemetry.track(
                        kind=it.get("kind") or "click",
                        name=it.get("name") or "unknown",
                        tenant=it.get("tenant") or body.get("tenant") or "default",
                        ok=bool(it.get("ok", True)),
                        detail=str(it.get("detail") or ""),
                        duration=float(it.get("duration") or 0),
                        meta=it.get("meta") or {})
                    n += 1
                return self._json({"ok": True, "count": n})

            if path == "/api/telemetry/feedback":
                text = str(body.get("text") or "").strip()
                if not text:
                    return self._json({"ok": False, "error": "反馈内容为空"}, 400)
                fid = PLATFORM.telemetry.feedback(
                    text=text, kind=body.get("kind") or "general",
                    tenant=body.get("tenant") or "default",
                    rating=int(body.get("rating") or 0),
                    meta=body.get("meta") or {})
                return self._json({"ok": True, "id": fid})

            if path == "/api/settings/products":
                return self._json(_save_products(body))

            # ══ 商业化接口 ══
            if path == "/api/billing/license":
                # 导入授权卡（平台方签发 → 商家粘贴 → 本地离线验签）
                tenant = body.get("tenant") or "default"
                token = parse_card(body.get("license") or body.get("token") or "")
                valid, payload, reason = verify_license(token)
                if not valid:
                    return self._json({"ok": False, "error": reason}, 400)
                plan = payload.get("plan") or "free"
                exp = payload.get("expires_at")
                PLATFORM.entitlement.store.set_plan(
                    tenant, plan,
                    expires_at=float(exp) if exp else None,
                    license_sig=token[:40], license_key=payload.get("fp") or "")
                return self._json({"ok": True, "plan": plan,
                                   "expires_at": exp,
                                   "shop_name": payload.get("shop_name", ""),
                                   "snapshot": PLATFORM.entitlement.snapshot(tenant)})

            if path == "/api/billing/plan":
                # 手动切档（渠道商代开 / 内部测试用；正式走授权卡）
                tenant = body.get("tenant") or "default"
                plan = body.get("plan") or "free"
                exp = body.get("expires_at")
                PLATFORM.entitlement.store.set_plan(
                    tenant, plan, expires_at=float(exp) if exp else None)
                return self._json({"ok": True,
                                   "snapshot": PLATFORM.entitlement.snapshot(tenant)})

            if path == "/api/openapi/keys":
                tenant = body.get("tenant") or "default"
                # ⛔ 开放 API 是付费功能 → 必须校验权益
                if not PLATFORM.entitlement.can("feat.open_api", tenant):
                    return self._json({
                        "error": "开放 API 是专业版功能",
                        "upgrade_required": "feat.open_api"}, 402)
                k, raw = PLATFORM.api_keys.create(
                    tenant, body.get("name") or "默认",
                    body.get("scopes") or ["*"])
                return self._json({"ok": True, "id": k.id,
                                   "key": raw, "display": k.prefix + "••••" + k.suffix,
                                   "warning": "明文只显示这一次，请立刻保存"})

            if path == "/api/openapi/keys/revoke":
                tenant = body.get("tenant") or "default"
                ok = PLATFORM.api_keys.revoke(body.get("id") or "", tenant)
                return self._json({"ok": ok})

            if path == "/api/openapi/webhooks":
                tenant = body.get("tenant") or "default"
                if not PLATFORM.entitlement.can("feat.open_api", tenant):
                    return self._json({
                        "error": "Webhook 是专业版功能",
                        "upgrade_required": "feat.open_api"}, 402)
                w = PLATFORM.webhooks.create(tenant, body.get("url") or "",
                                            body.get("events") or ["*"])
                return self._json({"ok": True, "id": w.id, "url": w.url,
                                   "secret": w.secret,
                                   "events": w.events})

            if path == "/api/openapi/webhooks/delete":
                tenant = body.get("tenant") or "default"
                ok = PLATFORM.webhooks.delete(body.get("id") or "", tenant)
                return self._json({"ok": ok})

            if path == "/api/packs/own":
                # 购买行业增值包 → 解锁权益 + 安装插件
                tenant = body.get("tenant") or "default"
                pack_id = body.get("pack_id") or ""
                packs = {p.id: p for p in PLATFORM.packs.catalog()}
                pack = packs.get(pack_id)
                if not pack:
                    return self._json({"error": "功能包不存在"}, 404)
                need = pack.requires
                # ⛔ 功能包有「最低档位」要求
                #    （比如某包要求至少 basic 档，free 档买了也用不了）
                if need and plan_rank(PLATFORM.entitlement.plan_of(tenant)) < \
                        plan_rank(need):
                    return self._json({
                        "error": f"需要 {need} 档位及以上",
                        "upgrade_required": need}, 402)
                PLATFORM.packs.own(pack_id, months=int(body.get("months") or 1))
                # ⭐ 关键：**解锁权益**，否则买了包能力还是被付费墙拦
                #    包里的 entitlements（如 feat.pack_fresh）写进订阅记录
                sub = PLATFORM.entitlement.store.get(tenant)
                feats = dict(PLANS.get(sub.plan, PLANS["free"])["features"])
                for e in (pack.entitlements or []):
                    if e:
                        feats[e] = True
                # 把额外解锁的权益存进订阅的 features 覆盖
                # ⛔⛔⛔ **判断条件必须是 `not base.get(k)`，不是 `k not in base`**
                #    原来写 `k not in base` → 档位里已声明该 key（哪怕是 False）
                #    → 永远被过滤掉 → **买了包也不解锁**
                #    → 现象：商家付了钱，包买了，功能还是锁着
                base = PLANS.get(sub.plan, PLANS["free"])["features"]
                sub.extra_features = {k: v for k, v in feats.items()
                                      if v and not base.get(k)}
                PLATFORM.entitlement.store.save(sub)
                PLATFORM.reload()
                return self._json({"ok": True, "pack": pack_id,
                                   "unlocked": pack.entitlements,
                                   "snapshot": PLATFORM.packs.snapshot(),
                                   "billing": PLATFORM.entitlement.snapshot(tenant)})

            return self._json({"error": "未知接口"}, 404)
        except Exception as e:
            traceback.print_exc()
            return self._json({"error": f"{type(e).__name__}: {e}"}, 500)

    # ── DELETE ──
    def do_DELETE(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        try:
            if path.startswith("/api/knowledge/docs/"):
                did = path.split("/")[4]
                tenant = (urllib.parse.parse_qs(parsed.query)
                          .get("tenant") or ["default"])[0]
                ok = PLATFORM.ledger.delete_doc(did, tenant)
                return self._json({"ok": ok})
            return self._json({"error": "未知接口"}, 404)
        except Exception as e:
            return self._json({"error": f"{type(e).__name__}: {e}"}, 500)


# ═════════════════════════════════════════════════════════════════════
#  设置（API Key 存取）
# ═════════════════════════════════════════════════════════════════════
SETTINGS_FILE = ROOT / "07_知识库" / "settings.json"


def _settings_payload() -> dict:
    """返回平台设置 + 生图通道状态（**不返回 key 明文**）。"""
    import importlib.util
    data = {"keys": {}, "channels": [], "products": []}
    if SETTINGS_FILE.exists():
        try:
            raw = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
            for k, v in (raw.get("keys") or {}).items():
                data["keys"][k] = {"set": bool(v), "masked": _mask(v)}
            # ⭐ **商品价目表**（商家填一次，之后接龙/表格自动算金额）
            #    2026-11-24 实测发现：接龙解析出来了但金额全是 0
            #    → 因为没有价格 → 商家每次都要手动补 → 又劝退一次
            data["products"] = raw.get("products") or []
        except Exception:
            pass
    # 通道状态
    try:
        spec = importlib.util.spec_from_file_location(
            "_cap_image_gen_capabilities",
            ROOT / "02_能力包" / "image_gen" / "capabilities.py")
        mod = importlib.util.module_from_spec(spec)
        import sys as _s
        _s.modules[spec.name] = mod
        spec.loader.exec_module(mod)
        ark = mod.ArkClient()
        jm = mod.JimengClient()
        poll = mod.PollinationsClient()
        data["channels"] = [
            {"id": "pollinations", "name": "免费通道 Pollinations（默认）",
             "available": poll.available,
             "price": "⭐ 0 元（永久免费）",
             "note": "匿名·无需 key·无需绑卡·768×768·约2/3概率成功（自动重试5次）"
                     "｜右下角带小标识（反而满足《AI标识办法》）"},
            {"id": "ark", "name": "火山方舟 ARK",
             "available": ark.available,
             "price": "0.12–0.13 元/张",
             "note": "交互编辑 / 原生RGBA / 图层拆分 / 最大IPM 500"},
            {"id": "jimeng", "name": "即梦 AI",
             "available": jm.available,
             "price": "免费 200 次，之后 0.2–0.22 元/图",
             "note": "并发 1；扩并发 500 元/日/并发"},
        ]
    except Exception as e:
        data["channels_error"] = str(e)
    return data


def _mask(v: str) -> str:
    if not v:
        return ""
    return v[:4] + "*" * max(0, len(v) - 8) + v[-4:] if len(v) > 10 else "***"


def _openapi_spec() -> dict:
    """
    生成 OpenAPI 3.1 规范（付费版给开发者用）。

    ⛔ **只暴露白名单接口**
       内部接口（设置、授权卡导入等）**绝不能出现在公开文档里**
       → 否则开发者会拿它当内部管理接口用
    """
    def op(summary, tag, params=None, body=None):
        o = {"summary": summary, "tags": [tag],
             "responses": {"200": {"description": "成功"}}}
        if params:
            o["parameters"] = [
                {"name": p["name"], "in": p.get("in", "query"),
                 "required": p.get("required", False),
                 "schema": {"type": p.get("type", "string")},
                 "description": p.get("desc", "")}
                for p in params]
        if body:
            o["requestBody"] = {"required": True,
                                "content": {"application/json": {
                                    "schema": {"type": "object"}}}}
        return o

    tenant_p = {"name": "tenant", "type": "string", "required": True,
                "desc": "商家租户标识（授权卡里绑定的）"}

    return {
        "openapi": "3.1.0",
        "info": {
            "title": "社群 AI 智能体平台 · 开放 API",
            "version": "1.0.0",
            "description": (
                "把平台能力接进你自己的系统（收银台/ERP/小程序/公众号）。\n\n"
                "**鉴权**：所有接口需 `Authorization: Bearer sgai_xxx`\n\n"
                "**限流**：单 Key 20 次/分钟；每日总额度见 `/api/openapi/keys`\n\n"
                "**幂等**：Webhook 带 `event_id`，重复投递请按此去重"),
        },
        "servers": [{"url": "http://127.0.0.1:8945",
                     "description": "本地服务（商家自己的电脑）"}],
        "components": {
            "securitySchemes": {
                "bearerAuth": {"type": "http", "scheme": "bearer"}},
            "schemas": {
                "RunRequest": {
                    "type": "object",
                    "required": ["agent_id", "inputs"],
                    "properties": {
                        "agent_id": {"type": "string",
                                     "example": "groupon"},
                        "inputs": {"type": "object",
                                   "description": "商品/价格/照片等入参"},
                        "tenant": {"type": "string"}}},
                "RunResult": {
                    "type": "object",
                    "properties": {
                        "run_id": {"type": "string"},
                        "status": {"type": "string",
                                   "enum": ["done", "failed", "blocked",
                                            "running"]},
                        "outputs": {"type": "object"},
                        "cost_yuan": {"type": "number"},
                        "upgrade_required": {"type": "string"}}},
            },
        },
        "security": [{"bearerAuth": []}],
        "paths": {
            "/api/health": {"get": op("健康检查", "系统")},
            "/api/agents": {"get": op("智能体列表", "智能体")},
            "/api/agents/{id}/run": {
                "post": op("运行一个智能体（核心接口）", "智能体",
                           params=[{"name": "id", "in": "path",
                                    "required": True}],
                           body=True)},
            "/api/runs": {"get": op("运行记录", "运行",
                                    params=[tenant_p])},
            "/api/artifacts": {"get": op("产出物列表", "运行",
                                         params=[tenant_p])},
            "/api/artifacts/{id}/rate": {
                "post": op("反馈「好/不好」", "运行",
                           params=[{"name": "id", "in": "path",
                                    "required": True}], body=True)},
            "/api/knowledge/docs": {
                "get": op("业务事实库", "知识库", params=[tenant_p]),
                "post": op("写入/修改业务事实", "知识库", body=True)},
            "/api/knowledge/scores": {
                "get": op("效果反馈（维度表现）", "知识库", params=[tenant_p])},
            "/api/billing/subscription": {
                "get": op("当前订阅与配额", "订阅", params=[tenant_p])},
            "/api/openapi/keys": {
                "get": op("API Key 列表与用量", "开放平台", params=[tenant_p])},
        },
    }


def _save_products(body: dict) -> dict:
    """保存商品价目表（商家填一次，之后接龙/表格导入自动算金额）。

    ⛔ **只存商品和价格**，不存任何密钥。
    """
    items = body.get("products") or []
    clean = []
    for it in items:
        if not isinstance(it, dict):
            continue
        name = str(it.get("name") or "").strip()
        if not name:
            continue
        try:
            price = float(it.get("price") or 0)
        except (TypeError, ValueError):
            price = 0.0
        clean.append({"name": name, "price": price,
                      "unit": str(it.get("unit") or "").strip()})
    raw = {}
    if SETTINGS_FILE.exists():
        try:
            raw = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
        except Exception:
            raw = {}
    raw["products"] = clean
    SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
    SETTINGS_FILE.write_text(
        json.dumps(raw, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"ok": True, "products": clean, "count": len(clean)}


def _save_keys(body: dict) -> dict:
    """保存商家自己的 API Key（写到平台本地 settings.json，不进日志）。"""
    SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
    raw = {}
    if SETTINGS_FILE.exists():
        try:
            raw = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
        except Exception:
            raw = {}
    keys = raw.get("keys") or {}
    for k, v in (body.get("keys") or {}).items():
        v = (v or "").strip()
        if v:
            keys[k] = v
    raw["keys"] = keys
    raw["updated_at"] = time.time()
    SETTINGS_FILE.write_text(json.dumps(raw, ensure_ascii=False, indent=2),
                             encoding="utf-8")
    # ⛔ 同步到进程环境（让能力能读到）
    os.environ.update({k: v for k, v in keys.items()})
    return {"ok": True, "keys": {k: _mask(v) for k, v in keys.items()}}


def serve(host: str = HOST, port: int = PORT, open_browser: bool = True):
    srv = ThreadingHTTPServer((host, port), Handler)
    url = f"http://{host}:{port}/"
    print(f"[platform] 中控面板: {url}")
    print(f"[platform] 智能体 {len(PLATFORM.agents)} 个 / 能力 {len(PLATFORM.caps)} 个")
    if open_browser:
        def _open():
            time.sleep(1.0)
            try:
                import webbrowser
                webbrowser.open(url)
            except Exception:
                pass
        threading.Thread(target=_open, daemon=True).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()


if __name__ == "__main__":
    serve()
