"""下载路由逻辑直测（不经 HTTP，避免端口占用干扰）"""
import sys
import time
from pathlib import Path

sys.path.insert(0, '01_平台核心')
import delivery

# 找到已发布的包
pkgs = list(delivery.DIST_DIR.glob("*.zip")) if delivery.DIST_DIR.exists() else []
print("分发目录包数:", len(pkgs))
if not pkgs:
    print("无包")
    raise SystemExit

pkg = pkgs[0].name
print("包:", pkg)

# ① 正常令牌
meta_f = list(delivery.DIST_DIR.glob("*.meta.json"))
tok = ""
for m in meta_f:
    import json
    d = json.loads(m.read_text(encoding="utf-8"))
    if d.get("package") == pkg:
        tok = d.get("token", "")
print("有令牌:", bool(tok))

c1 = delivery.check_token(tok, package=pkg)
print("① 正常令牌 →", c1.get("ok"), c1.get("target", ""), "过期:",
      time.strftime("%Y-%m-%d %H:%M", time.localtime(c1.get("expires_at", 0))))

# ② 空令牌
print("② 空令牌 →", delivery.check_token("", package=pkg).get("reason"))
# ③ 错令牌
print("③ 错令牌 →", delivery.check_token("x.y.z", package=pkg).get("reason"))
# ④ 包名不匹配
print("④ 包名不匹配 →", delivery.check_token(tok, package="别的.zip").get("reason"))
# ⑤ 过期令牌
exp = delivery.make_token(pkg, target="T", expires_at=time.time() - 5)
print("⑤ 过期令牌 →", delivery.check_token(exp, package=pkg).get("reason"))
# ⑥ 篡改目标客户
parts = tok.split(".")
forged = f"{parts[0]}.别人客户.{parts[2]}"
print("⑥ 篡改目标 →", delivery.check_token(forged, package=pkg).get("reason"))
