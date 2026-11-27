# -*- coding: utf-8 -*-
"""
实时监控终端（平台方专用）
============================

⭐ 这个工具是给**平台方（你自己）**用的，不是给商家
   → 不进安装包，或作为独立工具单独分发
   → 它连的是**你自己机器上**的本地服务（8945 端口）

能实时看到：
  · 谁在用（哪个租户）、用了哪个智能体
  · 点了哪些功能（死功能一眼看���）
  · 哪个环节失败 / 慢（卡点定位）
  · 商家说了什么（原话反馈）
  · 错误率、失败步骤分布

⛔ **只读本机数据**，不联网、不上传。

用法：
    python 监控终端.py                    # 连默认 8945
    python 监控终端.py --port 8946        # 指定端口
    python 监控终端.py --once             # 打一屏就退出（截图用）
    python 监控终端.py --interval 1       # 1 秒刷新
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

try:
    from rich.console import Console, Group
    from rich.live import Live
    from rich.panel import Panel
    from rich.table import Table
    from rich.layout import Layout
    from rich.text import Text
    RICH = True
except Exception:
    RICH = False


BASE = "http://127.0.0.1:{port}"


# ═════════════════════════════════════════════════════════════════════
#  取数
# ═════════════════════════════════════════════════════════════════════
def api(path: str, port: int, timeout: float = 3.0):
    url = f"{BASE.format(port=port)}{path}"
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            return json.loads(e.read().decode("utf-8"))
        except Exception:
            return {"error": f"HTTP {e.code}"}
    except Exception as e:
        return {"error": str(e)}


def fetch_all(port: int) -> dict:
    return {
        "stats": api("/api/telemetry/stats?hours=24", port),
        "events": api("/api/telemetry/recent?limit=120", port),
        "feedback": api("/api/telemetry/feedback?limit=40", port),
        "alerts": api("/api/telemetry/alerts?window=30", port),
        "health": api("/api/health", port),
        # ⭐ 问答层（2026-11-24）
        "demands": api("/api/unknown-demands?limit=30", port),
        "model": api("/api/model/status", port),
        "services": api("/api/services", port),
    }


def beep(times: int = 2):
    """出错时响一下 —— 不用一直盯着屏幕。"""
    try:
        import winsound
        for _ in range(times):
            winsound.Beep(1200, 220)
            winsound.Beep(800, 220)
    except Exception:
        try:
            sys.stdout.write("\a")
            sys.stdout.flush()
        except Exception:
            pass


# ═════════════════════════════════════════════════════════════════════
#  渲染（无 rich 时的降级版本）
# ═════════════════════════════════════════════════════════════════════
# ═════════════════════════════════════════════════════════════════════
#  名字 → 人能看懂的标签
#  ⛔ 商家/平台方看的是「解析接龙」，不是「btnParseGroup」
# ═════════════════════════════════════════════════════════════════════
LABELS = {
    "btnRun": "开始生成",
    "btnParseGroup": "解析群接龙",
    "btnParseTable": "识别收银表格",
    "btnUseOrders": "用导入数据跑经营",
    "btnAddProduct": "加商品到价目表",
    "btnFeedback": "点反馈",
    "feedback_submitted": "提交了反馈",
    "btnReload": "重新装载",
    "btnUseTable": "用表格数据跑经营",
    "daily_mode": "切到「跑经营」",
    "content_mode": "切到「发内容」",
    "group": "导入·群接龙",
    "table": "导入·表格",
    "normalize": "导入·标准化",
    "facts": "组装事实底座",
    "copy": "生成文案",
    "bg": "生成背景图",
    "poster": "生成海报",
    "poster_text": "提取海报文字",
    "compliance": "合规预检",
    "profiles": "客户档案",
    "tags": "客户打标",
    "repurchase": "算该联系谁",
    "channel": "渠道效果",
    "inventory": "查库存",
    "cashier": "算今天的账",
    "cashflow": "算应收",
    "complaints": "处理客诉",
    "qualification": "查证照",
    "report": "出经营日报",
    "anomaly": "查异常",
    "groupon": "智能体·发内容",
    "daily_ops": "智能体·跑经营",
    "import_ops": "智能体·一键导入",
    "copy_only": "智能体·写文案",
    # ── 问答层状态（2026-11-24）──
    "done": "问答·已匹配",
    "need_input": "问答·待补充信息",
    "unmatched": "问答·未开发",
    "out_of_scope": "问答·越界拒绝",
    "error": "问答·出错",
}


def label_for(name: str) -> str:
    if name in LABELS:
        return LABELS[name]
    if name.startswith("api_error:"):
        return "接口报错 " + name[10:].replace("/api/", "")
    if name.startswith("api_fail:"):
        return "接口不通 " + name[9:].replace("/api/", "")
    if name.startswith("tab-"):
        return "切到 " + name[4:]
    if name.startswith("js_error"):
        return "前端报错"
    return name


def render_plain(d: dict) -> str:
    st = d.get("stats") or {}
    hl = d.get("health") or {}
    lines = []
    lines.append("=" * 64)
    lines.append(f" 社群 AI 平台 · 实时监控   {datetime.now():%Y-%m-%d %H:%M:%S}")
    lines.append("=" * 64)
    if hl.get("error"):
        lines.append(f" ⚠ 服务未连接: {hl.get('error')}")
    else:
        lines.append(f" 服务: 在线  智能体 {hl.get('agents')}  能力 {hl.get('capabilities')}")
    lines.append("")
    lines.append(f" 24 小时: 事件 {st.get('total',0)}  错误 {st.get('errors',0)}"
                 f"  错误率 {st.get('error_rate',0)*100:.1f}%  反馈 {st.get('feedback',0)}")
    lines.append("")
    lines.append(" ── 功能点击排行 ──")
    by = st.get("by_name") or {}
    for name, v in sorted(by.items(), key=lambda x: -x[1].get("total", 0))[:15]:
        bar = "█" * min(30, v.get("total", 0))
        fail = f"  失败{v.get('fail',0)}" if v.get("fail") else ""
        lines.append(f"   {name[:22]:<24} {v.get('total',0):>4} {bar}{fail}")
    lines.append("")
    lines.append(" ── 最近事件 ──")
    for e in (d.get("events") or {}).get("events", [])[:12]:
        mark = "✔" if e.get("ok") else "✘"
        ts = datetime.fromtimestamp(e.get("ts", 0)).strftime("%H:%M:%S")
        lines.append(f"   {ts} {mark} [{e.get('kind','')[:8]:<8}] {e.get('name','')[:26]:<28}"
                     f" {str(e.get('detail',''))[:26]}")
    lines.append("")
    lines.append(" ── 未开发需求池（按次数排序）──")
    dms = (d.get("demands") or {}).get("demands") or []
    if not dms:
        lines.append("   （还没有商家要过新功能）")
    for x in dms[:10]:
        lines.append(f"   [{x.get('hits', 1)}次] {str(x.get('text',''))[:48]}")
    ms = (d.get("model") or {}).get("status") or {}
    mu = (d.get("model") or {}).get("usage") or {}
    lines.append("")
    lines.append(f" ── 模型通道 ── {ms.get('model', '不可用')}  "
                 f"调用 {mu.get('calls', 0)} 次  "
                 f"成功率 {mu.get('success_rate', 0)*100:.0f}%")
    lines.append("")
    lines.append(" ── 商家反馈 ──")
    fbs = (d.get("feedback") or {}).get("feedback", [])
    if not fbs:
        lines.append("   （还没有反馈）")
    for f in fbs[:8]:
        ts = datetime.fromtimestamp(f.get("ts", 0)).strftime("%m-%d %H:%M")
        lines.append(f"   {ts} [{f.get('kind','')[:8]}] {str(f.get('text',''))[:52]}")
    lines.append("")
    lines.append(" Ctrl+C 退出")
    return "\n".join(lines)


# ═════════════════════════════════════════════════════════════════════
#  rich 版渲染
# ═════════════════════════════════════════════════════════════════════
def render_rich(d: dict, console: Console) -> Group:
    st = d.get("stats") or {}
    hl = d.get("health") or {}

    # ── 顶部状态 ──
    head = Table.grid(expand=True)
    head.add_column()
    head.add_column(justify="right")
    if hl.get("error"):
        head.add_row(Text("⚠ 服务未连接", style="bold red"),
                     Text(str(hl.get("error"))[:40], style="red"))
    else:
        head.add_row(
            Text("● 在线", style="bold green"),
            Text(f"智能体 {hl.get('agents', 0)}  ·  能力 {hl.get('capabilities', 0)}",
                 style="dim"))
    header = Panel(head, title="[bold]社群 AI 平台 · 实时监控[/]",
                    subtitle=f"[dim]{datetime.now():%Y-%m-%d %H:%M:%S}[/]",
                    border_style="cyan", padding=(0, 1))

    # ── 告警区（只在有问题时出现）──
    alerts = (d.get("alerts") or {}).get("alerts") or []
    alert_panel = None
    if alerts:
        at = Table.grid(expand=False, pad_edge=False)
        for a in alerts[:5]:
            lv = a.get("level", "info")
            ico = {"error": "[bold red]X 严重[/]", "warn": "[yellow]! 警告[/]",
                   "info": "[cyan]i 提示[/]"}.get(lv, "[cyan]-[/]")
            at.add_row(ico, Text(str(a.get("title", ""))[:34], style="bold"),
                       Text(str(a.get("detail", ""))[:56], style="dim"))
        alert_panel = Panel(at, title="[bold red]需要你处理[/]",
                            border_style="red", padding=(0, 1))

    # ── 关键指标 ──
    total = st.get("total", 0)
    errs = st.get("errors", 0)
    rate = st.get("error_rate", 0)
    kpi = Table.grid(expand=True)
    for i in range(5):
        kpi.add_column(justify="center")
    kpi.add_row(
        Text(str(total), style="bold cyan"),
        Text(str(errs), style="bold red" if errs else "dim"),
        Text(f"{rate*100:.1f}%", style="bold red" if rate > 0.1 else
             ("yellow" if rate > 0 else "green")),
        Text(str(st.get("feedback", 0)), style="bold magenta"),
        Text(str(len(st.get("by_name") or {})), style="bold white"))
    kpi.add_row(
        Text("事件", style="dim"), Text("错误", style="dim"),
        Text("错误率", style="dim"), Text("反馈", style="dim"),
        Text("功能数", style="dim"))
    kpi_panel = Panel(kpi, title="[dim]24 小时[/]", border_style="dim", padding=(0, 1))

    # ── 功能点击排行 ──
    # ⛔⛔⛔ **列宽必须用固定宽度，不能用 ratio**（2026-11-24 实测踩到）
    #    ratio 列在固定宽度的 Panel 里会被压到最小 → 名字全变「…」
    #    → 排行榜失去意义（看不出是哪个功能）
    #    ✅ 按整块面板宽度反推每列的具体字符数
    total_w = console.width if console else 100
    if total_w >= 108:
        panel_w = int(total_w * 0.40) - 10
    else:
        panel_w = total_w - 8
    # ⛔⛔⛔ **列宽总和不能超过面板宽**（2026-11-24 实测踩到）
    #    原来 name_w=16 + 次数5 + bar6 + 失败5 = 32，但面板只有 28
    #    → 超出的列被 Panel 裁掉 → **次数和条形图全空**
    #    ✅ 先留出固定列（次数5 + 失败5 + 分隔），剩下的分给名字和条形
    FIXED = 7          # 失败列5 + 分隔
    usable = max(14, panel_w - FIXED)
    name_w = max(12, min(26, int(usable * 0.50)))
    bar_w = max(8, usable - name_w)

    # ⛔ expand=False：固定宽度列才不会被挤掉
    clicks = Table(expand=False, show_edge=False, pad_edge=False)
    clicks.add_column("功能", width=name_w, no_wrap=True, overflow="ellipsis")
    clicks.add_column("", width=bar_w, no_wrap=True)
    clicks.add_column("失败", justify="right", width=5)
    by = st.get("by_name") or {}
    mx = max([v.get("total", 0) for v in by.values()] or [1])
    for name, v in sorted(by.items(), key=lambda x: -x[1].get("total", 0))[:12]:
        name = label_for(name)
        n = v.get("total", 0)
        f = v.get("fail", 0)
        bar = "█" * max(1, int(bar_w * n / mx))
        style = "red" if f else "green"
        clicks.add_row(Text(name, style="bold" if f else ""),
                       Text(bar + f" {n}", style=style),
                       Text(str(f), style="red" if f else "dim"))
    if not by:
        clicks.add_row(Text("（还没有数据）", style="dim"), "", "", "")
    clicks_panel = Panel(clicks, title="[bold]功能使用排行[/]"
                         "[dim]（失败>0 说明这里有问题）[/]",
                         border_style="blue", padding=(0, 1))

    # ── 最近事件 ──
    ev = Table(expand=False, show_edge=False, pad_edge=False)
    ev_w = int(total_w * 0.32) - 6 if total_w >= 108 else total_w - 6
    ev.add_column("时间", width=9, style="dim", no_wrap=True)
    ev.add_column("", width=2)
    ev.add_column("类型", width=7, no_wrap=True)
    ev.add_column("名称", width=max(12, ev_w // 3), no_wrap=True, overflow="ellipsis")
    ev.add_column("详情", width=max(12, ev_w - ev_w // 3 - 20), style="dim",
                  overflow="ellipsis", no_wrap=True)
    events = (d.get("events") or {}).get("events", [])[:14]
    for e in events:
        ok = e.get("ok", 1)
        ts = datetime.fromtimestamp(e.get("ts", 0)).strftime("%H:%M:%S")
        kind = e.get("kind", "")
        kstyle = {"error": "red", "feedback": "magenta", "run": "green",
                  "click": "cyan", "step": "dim"}.get(kind, "white")
        ev.add_row(Text(ts), Text("✔" if ok else "✘",
                                  style="green" if ok else "bold red"),
                   Text(kind, style=kstyle),
                   Text(label_for(str(e.get("name", "")))[:24],
                        style="bold" if not ok else ""),
                   Text(str(e.get("detail", ""))[:40]))
    if not events:
        ev.add_row("", "", Text("（还没有事件）", style="dim"), "")
    ev_panel = Panel(ev, title="[bold]实时事件流[/]", border_style="green",
                      padding=(0, 1))

    # ── 反馈 ──
    fb = Table(expand=False, show_edge=False, pad_edge=False)
    fb_w = int(total_w * 0.26) - 6 if total_w >= 108 else total_w - 6
    fb.add_column("时间", width=11, style="dim", no_wrap=True)
    fb.add_column("类型", width=9, style="magenta", no_wrap=True)
    fb.add_column("内容", width=max(16, fb_w - 21), overflow="ellipsis", no_wrap=True)
    fbs = (d.get("feedback") or {}).get("feedback", [])[:10]
    for f in fbs:
        ts = datetime.fromtimestamp(f.get("ts", 0)).strftime("%m-%d %H:%M")
        fb.add_row(Text(ts), Text(str(f.get("kind", ""))[:10]),
                   Text(str(f.get("text", ""))[:70]))
    if not fbs:
        fb.add_row("", "", Text("（还没有反馈 —— 在平台上点「反馈」就会出现在这里）",
                                style="dim"))
    fb_panel = Panel(fb, title="[bold]商家反馈[/]", border_style="magenta",
                     padding=(0, 1))

    # ── 布局（按终端宽度自适应）──
    #    ⛔ 窄终端（默认 79 列）用三栏会把名字压成「…」
    #    → 宽度够 → 左右分栏；宽度不够 → 纵向堆叠
    width = console.width if console else 100
    if width >= 108:
        lay = Layout()
        if alert_panel is not None:
            lay.split_column(
                Layout(header, name="head", size=4),
                Layout(alert_panel, name="alert", size=len(alerts[:5]) + 2),
                Layout(kpi_panel, name="kpi", size=4),
                Layout(model_panel, name="model", size=4),
                Layout(demands_panel, name="demands", size=9),
                Layout(name="main", ratio=1))
        else:
            lay.split_column(
                Layout(header, name="head", size=4),
                Layout(kpi_panel, name="kpi", size=4),
                Layout(model_panel, name="model", size=4),
                Layout(demands_panel, name="demands", size=9),
                Layout(name="main", ratio=1))
        lay["main"].split_row(
            Layout(clicks_panel, name="clicks", ratio=1),
            Layout(ev_panel, name="events", ratio=2),
            Layout(fb_panel, name="fb", ratio=2))
    else:
        # ⛔ **窄终端路径必须自己建 lay**（原来漏了 → UnboundLocalError）
        lay = Layout()
        parts = [Layout(header, name="head", size=4)]
        if alert_panel is not None:
            parts.append(Layout(alert_panel, name="alert",
                                 size=len(alerts[:5]) + 2))
        parts += [
            Layout(kpi_panel, name="kpi", size=4),
            Layout(model_panel, name="model", size=4),
            Layout(demands_panel, name="demands", size=8),
            Layout(clicks_panel, name="clicks", size=12),
            Layout(ev_panel, name="events", ratio=2),
            Layout(fb_panel, name="fb", size=9)]
        lay.split_column(*parts)
    return lay


def main():
    ap = argparse.ArgumentParser(description="社群 AI 平台 · 实时监控终端")
    ap.add_argument("--port", type=int, default=8945, help="本地服务端口")
    ap.add_argument("--interval", type=float, default=2.0, help="刷新间隔（秒）")
    ap.add_argument("--once", action="store_true", help="只打一屏就退出")
    ap.add_argument("--hours", type=int, default=24, help="统计窗口（小时）")
    ap.add_argument("--export", metavar="FILE",
                    help="导出遥测包到文件（多商家汇总用）")
    ap.add_argument("--import", dest="imp", metavar="FILE",
                    help="导入别人的遥测包（汇总用）")
    ap.add_argument("--tenant", default="", help="只针对某个租户")
    args = ap.parse_args()

    # ── 导出 ──
    if args.export:
        import json as _json
        pkg = api(f"/api/telemetry/export?tenant={args.tenant}", args.port)
        if "error" in pkg:
            print(f"✘ 导出失败: {pkg['error']}")
            return 1
        with open(args.export, "w", encoding="utf-8") as f:
            _json.dump(pkg, f, ensure_ascii=False, indent=1)
        print(f"✅ 已导出 {len(pkg.get('events', []))} 条事件 + "
              f"{len(pkg.get('feedback', []))} 条反馈 → {args.export}")
        print("   把这个文件发给平台方，平台方用 --import 汇总。")
        return 0

    # ── 导入 ──
    if args.imp:
        import json as _json
        try:
            with open(args.imp, "r", encoding="utf-8") as f:
                pkg = _json.load(f)
        except Exception as e:
            print(f"✘ 读不了 {args.imp}: {e}")
            return 1
        body = _json.dumps({"package": pkg, "prefix": args.tenant}).encode()
        req = urllib.request.Request(
            f"{BASE.format(port=args.port)}/api/telemetry/import",
            data=body,
            headers={"Content-Type": "application/json"}, method="POST")
        try:
            res = _json.loads(urllib.request.urlopen(req, timeout=60).read())
            print(f"✅ 已导入 {res.get('imported', 0)} 条记录")
            return 0
        except Exception as e:
            print(f"✘ 导入失败: {e}")
            return 1

    if not RICH:
        print("⚠ rich 未安装，降级为纯文本模式")
        print("  pip install rich")
        while True:
            d = fetch_all(args.port)
            print("\033[2J\033[H", end="")
            print(render_plain(d))
            if args.once:
                return
            time.sleep(args.interval)

    console = Console()
    if args.once:
        d = fetch_all(args.port)
        console.print(render_rich(d, console))
        return

    console.print("[bold cyan]进入实时监控（Ctrl+C 退出）[/]")
    seen_alerts: set = set()
    with Live(console=console, refresh_per_second=4,
              screen=True) as live:
        while True:
            try:
                d = fetch_all(args.port)
                # ⭐ **新告警 → 响一声**（不用一直盯着屏幕）
                for a in (d.get("alerts") or {}).get("alerts") or []:
                    key = (a.get("title"), a.get("ts"))
                    if key not in seen_alerts:
                        seen_alerts.add(key)
                        if a.get("level") in ("error", "warn"):
                            beep(2)
                live.update(render_rich(d, console))
            except KeyboardInterrupt:
                break
            except Exception:
                pass
            time.sleep(args.interval)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(0)
