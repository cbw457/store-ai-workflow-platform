# -*- coding: utf-8 -*-
"""
GitHub 访问通道（国内网络适配）
================================

⭐ **背景**
   本机 **直连 github.com 不通**（curl http=000 / 21秒超时），
   但本机有代理在 `127.0.0.1:7897`（由用户侧代理软件提供）。
   → `gh` CLI 设置 `HTTPS_PROXY` 后可正常访问 GitHub API ✅
   → `ghproxy.net` 只能代理 raw 文件，**不支持 API 路径**（返回 Invalid input）

🧭 **本模块是「怎么拿到 GitHub 内容」的唯一入口**
   · API（列目录/搜索/读文件）→ 走 `gh` CLI + 代理
   · raw 文件内容 → 走 `gh api` 的 `-H Accept: raw`（同样带代理）

⛔ **不写死代理地址**：从环境变量读，缺省 7897
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

#: ⭐ 本机代理（用户侧代理软件）
DEFAULT_PROXY = "http://127.0.0.1:7897"


def proxy_env() -> dict:
    """构造带代理的环境变量。"""
    p = os.environ.get("GH_PROXY") or DEFAULT_PROXY
    env = dict(os.environ)
    env["HTTPS_PROXY"] = p
    env["HTTP_PROXY"] = p
    env["GIT_PROXY_COMMAND"] = (
        f'git -c http.proxy={p} -c https.proxy={p}')
    return env


def gh(args, timeout: int = 120, check: bool = False) -> tuple[int, str, str]:
    """
    调 gh CLI（带代理）。

    ⭐ **args 可以是字符串或列表**
       字符串 → 按空格 split（简单场景）
       列表   → 原样传参（**路径含空格/中文时必须用这个**）

    返回 `(exit_code, stdout, stderr)`
    """
    _args = args.split() if isinstance(args, str) else list(args)
    try:
        r = subprocess.run(
            ["gh"] + _args,
            capture_output=True, text=True, timeout=timeout,
            env=proxy_env(), encoding="utf-8", errors="replace")
        return r.returncode, (r.stdout or ""), (r.stderr or "")
    except subprocess.TimeoutExpired:
        return 124, "", f"超时 {timeout}s"
    except FileNotFoundError:
        return 127, "", "找不到 gh CLI"
    except Exception as e:
        return 1, "", f"{type(e).__name__}: {e}"


def gh_json(args, timeout: int = 120) -> tuple[int, object]:
    """调 gh CLI 拿 JSON（args 可为字符串或列表）。"""
    code, out, err = gh(args, timeout=timeout)
    if code != 0:
        return code, {"_error": err.strip()[:300]}
    try:
        return code, json.loads(out or "null")
    except Exception:
        return code, {"_raw": out[:500]}


def list_repo_tree(repo: str, path: str = "", ref: str = "",
                    timeout: int = 120) -> list[dict]:
    """
    列出仓库某个目录下的条目。

    返回 `[{"name","path","type","size"}, ...]`
    """
    api = f"repos/{repo}/contents/{path}" if path else f"repos/{repo}/contents"
    if ref:
        api += f"?ref={ref}"
    code, data = gh_json(f"api {api}", timeout=timeout)
    if code != 0 or not isinstance(data, list):
        return []
    out = []
    for it in data:
        if not isinstance(it, dict):
            continue
        out.append({
            "name": str(it.get("name") or ""),
            "path": str(it.get("path") or ""),
            "type": str(it.get("type") or ""),
            "size": int(it.get("size") or 0),
        })
    return out


def fetch_file(repo: str, path: str, ref: str = "",
               timeout: int = 120) -> str:
    """
    取仓库里一个文件的原始内容。

    ⭐ **实现方式：contents API + base64 解码**
       ⛔ 不用 `gh api -H 'Accept: ...raw'` —— gh() 内部按空格 split 参数，
          `-H "Accept: application/vnd.github.raw"` 会被拆成两个错乱的参数 →
          返回空字符串（踩过）
       → contents API 返回 JSON（含 base64 content），自己解 —— **稳定且快**
    """
    import base64
    import urllib.parse
    api = f"repos/{repo}/contents/{path}"
    if ref:
        api += f"?ref={ref}"
    # ⭐⭐⭐ **路径 URL 编码 + 列表传参**（2026-11-27 中文源修法）
    #   中文源路径含中文与空格 → 不编码会被 gh 当成多个参数
    #   → 只编码路径段，保留斜杠
    _enc = urllib.parse.quote(api, safe="/")
    code, data = gh_json(["api", _enc], timeout=timeout)
    if code != 0 or not isinstance(data, dict):
        return ""
    content = data.get("content")
    if not content:
        # 文件过大时 API 不返回 content，走 download_url
        _dl = data.get("download_url") or ""
        if _dl:
            code2, out, _e = gh(
                f"api {api}", timeout=timeout)
            if out:
                return out
        return ""
    try:
        return base64.b64decode(content).decode("utf-8", "replace")
    except Exception:
        return ""


def search_repos(query: str, limit: int = 10,
                 timeout: int = 120) -> list[dict]:
    """搜仓库。返回 `[{"fullName","description","stars"}]`"""
    code, data = gh_json(
        f"search repos '{query}' --limit {limit} "
        f"--json fullName,description,stargazersCount", timeout=timeout)
    if code != 0 or not isinstance(data, list):
        return []
    return [{"fullName": str(d.get("fullName") or ""),
             "description": str(d.get("description") or ""),
             "stars": int(d.get("stargazersCount") or 0)}
            for d in data if isinstance(d, dict)]


def probe() -> dict:
    """通道自检（进流水线第一步）。"""
    code, out, err = gh("api rate_limit --jq .rate.limit")
    _ok = code == 0 and out.strip().isdigit()
    return {
        "ok": _ok,
        "limit": out.strip() if _ok else "",
        "error": err.strip()[:200] if not _ok else "",
        "proxy": os.environ.get("GH_PROXY") or DEFAULT_PROXY,
    }


if __name__ == "__main__":
    _p = probe()
    print(json.dumps(_p, ensure_ascii=False))
    sys.exit(0 if _p["ok"] else 1)
