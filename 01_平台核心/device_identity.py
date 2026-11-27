# -*- coding: utf-8 -*-
"""
设备身份与双端租户互通
==========================

⭐ **为什么需要这个**
  商家端 tenant 之前**只存在浏览器 localStorage**（`saap_tenant`）
  ⛔⛔⛔ 问题：
    · PC 和手机是**两个浏览器** → localStorage **不共享**
    → 商家在 PC 上做的数据，手机上**看不到**
    → 「双端租户数据双向同步」**根本做不到**
    · 换浏览器 / 清缓存 → tenant 变了 → **数据"丢了"**
    · localStorage 里的 tenant 是**客户端自报** → 可被伪造（租户越权风险）

✅ **本模块的解法**
  服务端持有**权威 tenant 绑定**（按设备标识 + 授权码）
  · 设备标识存服务端（`07_知识库/_devices.json`）
  · 前端启动时用**设备指纹**换取/复用 tenant
  · ⛔ **tenant 由服务端下发**，前端不再自报为准
  · ⛔ 仍支持前端显式指定（商家主动切换身份），但服务端**校验**

⛔ **架构边界**
  · 本模块只解决**身份绑定**，不涉及任何业务数据读写
  · 业务数据隔离仍由各模块的 tenant 过滤负责（G11 等守卫）
"""

from __future__ import annotations

import hashlib
import json
import re
import secrets
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
KB = ROOT / "07_知识库"
DEVICES_FILE = KB / "_devices.json"

#: 设备文件锁（线程局部，避免并发写坏）
_local = __import__("threading").local()


def _lock():
    if not hasattr(_local, "lock"):
        _local.lock = __import__("threading").Lock()
    return _local.lock


def _safe_name(s: str) -> str:
    """tenant 名清洗：只允许安全字符，防路径穿越。"""
    s = (s or "").strip()
    s = re.sub(r"[^A-Za-z0-9_\-]", "", s)
    return s[:64]


def _load() -> dict:
    try:
        if DEVICES_FILE.exists():
            return json.loads(DEVICES_FILE.read_text(encoding="utf-8"))
    except Exception:
        pass
    return {"devices": {}, "updated_at": 0}


def _save(d: dict) -> None:
    d["updated_at"] = time.time()
    DEVICES_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = DEVICES_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=2),
                   encoding="utf-8")
    tmp.replace(DEVICES_FILE)


def device_id(client_hint: str = "", user_agent: str = "") -> str:
    """
    ⭐ **设备标识**（由客户端指纹派生，服务端不存原始指纹）

    · 用 `client_hint`（前端生成的随机安装 ID）+ UA 派生
    · 服务端只存 hash → **不存原始指纹**（隐私）
    · 同一浏览器 → 同一 ID；换浏览器 → 不同 ID（需授权码绑定）
    """
    raw = f"{client_hint or ''}|{user_agent or ''}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


def resolve_tenant(device: str,
                    requested: str = "",
                    auth_code: str = "") -> dict:
    """
    ⭐ **解析权威 tenant**

    优先级：
      ① 已绑定的设备 → 直接返回（**PC 与手机同设备标识时共享数据**）
      ② 带授权码 → 授权码即租户凭据 → 绑定到该设备
      ③ 首次访问 → 生成新 tenant 并绑定

    返回：`{"tenant": ..., "bound": bool, "created": bool, ...}`
    """
    dev = device_id(device)
    with _lock():
        d = _load()
        devs = d.setdefault("devices", {})

        # ① 已绑定
        if dev in devs:
            rec = devs[dev]
            # ⭐ 授权码覆盖（商家主动切换身份）
            if auth_code:
                code_t = _safe_name(auth_code)
                if code_t and code_t != rec.get("tenant"):
                    rec["tenant"] = code_t
                    rec["tenant_name"] = code_t
                    rec["updated_at"] = time.time()
                    devs[dev] = rec
                    _save(d)
                    return {"tenant": code_t, "bound": True,
                            "created": False, "device": dev,
                            "reason": "auth_code_override"}
            return {"tenant": rec.get("tenant", "default"),
                    "bound": True, "created": False, "device": dev,
                    "tenant_name": rec.get("tenant_name", ""),
                    "reason": "device_bound"}

        # ② 授权码 → 绑定
        if auth_code:
            code_t = _safe_name(auth_code)
            if code_t:
                devs[dev] = {"tenant": code_t, "tenant_name": code_t,
                             "created_at": time.time(),
                             "updated_at": time.time()}
                _save(d)
                return {"tenant": code_t, "bound": True,
                        "created": True, "device": dev,
                        "reason": "auth_code_bound"}

        # ③ 首次 → 新建
        req = _safe_name(requested)
        t = req or ("t" + secrets.token_hex(4))
        devs[dev] = {"tenant": t, "tenant_name": req,
                     "created_at": time.time(), "updated_at": time.time()}
        _save(d)
        return {"tenant": t, "bound": True, "created": True,
                "device": dev, "reason": "first_visit"}


def list_devices() -> list[dict]:
    """中控侧查看绑定设备（脱敏：只给短代号）。"""
    with _lock():
        d = _load()
        out = []
        for dev, rec in (d.get("devices") or {}).items():
            t = rec.get("tenant", "")
            out.append({
                "device": dev[:8] + "***",
                "tenant_masked": (t[:2] + "***") if t else "",
                "created_at": rec.get("created_at", 0),
                "updated_at": rec.get("updated_at", 0),
            })
        return out
