# -*- coding: utf-8 -*-
"""
微信授权登录 · openid 获取（2026-11-26 阶段一）
=================================================

⭐ **隐私边界（不可越界）**
  本模块**只获取 openid**。
  ⛔ **不申请**昵称 / 头像 / 手机号 / 邮箱 / 性别 / 地区 / 位置
  ⛔ scope **固定为 `snsapi_login`**（网站应用扫码）
     → 这个 scope **只返回 openid**（+ unionid，跨应用同一主体）
     → ⛔ **不使用** `snsapi_userinfo`（那个 scope 会带回昵称/头像）
  ⛔ 不做「获取用户信息」二次调用 → 不落任何用户资料

⛔⛔⛔ **未配置时的行为（关键）**
──────────────────────────────────────────────────────────────
  正式商用：配置 `WECHAT_APP_ID` + `WECHAT_APP_SECRET` 环境变量
            → 真实调用微信开放平台 → 拿真 openid

  本地自测：**未配置** → 走**本地模拟通道**
            → 返回**明确标注为模拟**的 openid（`mock_` 前缀）
            → ⛔ 绝不伪装成真 openid
            → ⛔ 模拟 openid 一样受「一身份一租户」约束（不会污染真实数据）

  ⚠️ 模拟通道下产生的租户是**测试租户**，正式环境配置后自然消失
     （因为正式 openid 与 mock openid 不同 → 不同 tenant）
"""

from __future__ import annotations

import hashlib
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

#: 微信开放平台授权接口
WECHAT_AUTH_URL = "https://open.weixin.qq.com/connect/oauth2/authorize"
#: 微信开放平台 token 接口
WECHAT_TOKEN_URL = "https://api.weixin.qq.com/sns/oauth2/access_token"
#: 微信开放平台用户信息接口（本模块**不调用** —— 只取 openid）
WECHAT_USERINFO_URL = "https://api.weixin.qq.com/sns/userinfo"

#: ⛔ 超时（秒）
HTTP_TIMEOUT = 10


def _app_id() -> str:
    return os.environ.get("WECHAT_APP_ID", "").strip()


def _app_secret() -> str:
    return os.environ.get("WECHAT_APP_SECRET", "").strip()


def configured() -> bool:
    """是否已配置微信开放平台。"""
    return bool(_app_id() and _app_secret())


def build_authorize_url(ticket: str, redirect_uri: str = "",
                        scope: str = "snsapi_login") -> str:
    """
    ⭐ **构造 PC 扫码授权 URL**

    ⛔ `state` 承载一次性 ticket（回调时带回 → 防止伪造回调）
    ⛔ scope 固定 `snsapi_login` → **只返回 openid**
    """
    app = _app_id()
    if not app:
        # ⛔ 未配置 → 返回本地模拟授权页（明确标注）
        return (f"/static/wechat_mock.html?state={urllib.parse.quote(ticket)}"
                f"&mock=1")
    ru = redirect_uri or os.environ.get("WECHAT_REDIRECT_URI", "")
    params = {
        "appid": app,
        "redirect_uri": ru,
        "response_type": "code",
        "scope": scope,            # ⛔ 固定 snsapi_login（只给 openid）
        "state": ticket,           # 一次性票据
        "forcepopup": "true",      # PC 扫码弹窗
    }
    return WECHAT_AUTH_URL + "?" + urllib.parse.urlencode(params)


def _mock_openid(code: str) -> str:
    """
    ⭐ **本地模拟 openid**（仅未配置时）

    ⛔ 前缀 `mock_` → 一眼可辨不是真 openid
    ⛔ 由 code 派生 → **确定性**（同 code 恒定同 openid）
    ⛔ 不含任何真实用户信息
    """
    h = hashlib.sha256(("mock:" + code).encode("utf-8")).hexdigest()
    return "mock_" + h[:24]


def exchange_code_for_openid(code: str, mock: bool = False) -> dict:
    """
    ⭐ **用授权码换 openid**

    返回：`{"ok": True, "openid": "...", "mock": bool}`
          或 `{"ok": False, "error": "...", "code": "..."}`

    ⛔ **只取 openid**（+ unionid）—— 不再调 userinfo 接口
    ⛔ 失败 → 明确报错（不返回假 openid）

    ⭐ **未配置微信开放平台时 → 走本地模拟通道**
      · 返回的 openid 带 `mock_` 前缀 → **一眼可辨不是真 openid**
      · 由 code 派生 → 确定性（同 code 恒定同 openid）
      · ⛔ 模拟 openid 一样受「一身份一租户」约束
      · 正式环境配置 AppID/Secret 后 → 真 openid → 自然与模拟的不互通
        （模拟租户自然沉没，不会污染真实数据）
    """
    c = (code or "").strip()
    if not c:
        return {"ok": False, "error": "缺少授权码", "code": "missing_code"}

    # ⭐ 真实通道（已配置微信开放平台）
    if configured() and not mock:
        params = {
            "appid": _app_id(),
            "secret": _app_secret(),
            "code": c,
            "grant_type": "authorization_code",
        }
        url = WECHAT_TOKEN_URL + "?" + urllib.parse.urlencode(params)
        try:
            req = urllib.request.Request(
                url, headers={"User-Agent": "AgentPlatform"})
            with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT) as r:
                data = json.loads(r.read().decode("utf-8", "replace"))
        except urllib.error.HTTPError as e:
            return {"ok": False, "error": f"微信接口返回 {e.code}",
                    "code": "http_error"}
        except Exception as e:
            return {"ok": False,
                    "error": f"微信接口调用失败（{type(e).__name__}）",
                    "code": "network_error"}
        if not data.get("openid"):
            return {"ok": False,
                    "error": data.get("errmsg") or "未获取到 openid",
                    "code": str(data.get("errcode") or "no_openid")}
        return {"ok": True, "openid": data["openid"],
                "unionid": data.get("unionid", ""), "mock": False}

    # ⭐ 模拟通道（未配置 → 本地自测用）
    return {"ok": True, "openid": _mock_openid(c), "mock": True,
            "note": "本地模拟通道（未接入微信开放平台）"}



def wechat_mock_page(ticket: str) -> str:
    """
    ⭐ **本地模拟授权页**（PC 扫码自测用）

    ⛔ 页面**明确标注"模拟"** → 不会让人误以为是真微信
    ⛔ 只回传 openid 的哈希派生值 → 不含任何真实信息
    """
    safe = urllib.parse.quote(ticket or "")
    return f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>微信授权（本地模拟）</title>
<style>
 body{{margin:0;min-height:100vh;display:grid;place-items:center;
  background:#f6f7f9;font:15px/1.7 -apple-system,"Segoe UI","Microsoft YaHei",sans-serif;
  color:#1a1a1a}}
 .box{{max-width:380px;margin:0 20px;text-align:center;background:#fff;
  padding:28px 24px;border-radius:14px;box-shadow:0 10px 30px rgba(0,0,0,.08)}}
 .tag{{display:inline-block;background:#fff4e5;color:#b45309;
  border:1px solid #fcd9a0;border-radius:999px;padding:4px 12px;
  font-size:12px;margin-bottom:14px}}
 h1{{font-size:18px;margin:0 0 8px}}
 p{{color:#6b7280;font-size:13.5px;margin:0 0 18px}}
 button{{background:#07c160;color:#fff;border:0;border-radius:9px;
  padding:11px 26px;font:inherit;font-size:14px;cursor:pointer;width:100%}}
 .tip{{font-size:12px;color:#9aa1a9;margin-top:14px}}
</style></head>
<body><div class="box">
 <span class="tag">本地模拟通道</span>
 <h1>模拟微信授权</h1>
 <p>当前平台<strong>未接入微信开放平台</strong>（缺少 AppID/Secret）。<br>
    此页面仅用于本地自测，点击后生成一个<strong>模拟 openid</strong>，
    用于验证「扫码 → 登录 → 绑定租户 → 跨端互通」链路是否跑通。</p>
 <button id="btn">模拟授权并登录</button>
 <p class="tip">正式环境配置微信开放平台后，此页不会被访问。</p>
</div>
<script>
document.getElementById('btn').onclick = function () {{
  var code = 'mockcode_' + Date.now();
  fetch('/api/auth/wechat/oauth', {{
    method: 'POST',
    headers: {{'Content-Type': 'application/json'}},
    body: JSON.stringify({{code: code, ticket: {json.dumps(ticket)}}})
  }}).then(function (r) {{ return r.json(); }}).then(function (d) {{
    if (d && d.ok) {{
      try {{ localStorage.setItem('saap_auth_token', d.token); }} catch (e) {{}}
      try {{
        localStorage.setItem('saap_auth_session', JSON.stringify(d.session));
        localStorage.setItem('saap_auth_user',
          JSON.stringify({{username: d.session.username}}));
        localStorage.setItem('saap_tenant', d.session.tenant);
      }} catch (e) {{}}
      window.opener && window.opener.postMessage(
        {{type: 'saap_wechat_login', token: d.token, session: d.session}},
        '*');
      document.body.innerHTML =
        '<div class="box"><h1>✅ 授权成功</h1>' +
        '<p>可以关闭此页面，回到电脑继续。</p></div>';
    }} else {{
      alert('授权失败：' + ((d && d.error) || '未知错误'));
    }}
  }});
}};
</script></body></html>"""
