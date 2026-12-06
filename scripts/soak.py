#!/usr/bin/env python3
"""长跑观察脚本（2.1 迭代 C-4）：把"跑得久"变成一条曲线，而不是一句感觉。

做法：登录面板后按固定节奏轮询几个真实页面会用的接口，每 60 秒把
自检快照（RSS / fd / 线程 / 子进程 / 指标库与临时目录体积）写进 CSV。
跑完看两件事：

- RSS 是否单调上涨（稳态泄漏）；
- fd / 子进程是否回不到基线（句柄或子进程泄漏）。

用法（在面板所在机器上，内网模式）：

    python3 scripts/soak.py --base http://127.0.0.1:8787 \
        --password '你的密码' --minutes 120 --out soak.csv

只依赖标准库；不需要 token（用密码换会话 Cookie）。
"""

from __future__ import annotations

import argparse
import csv
import http.cookiejar
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request


def make_opener() -> urllib.request.OpenerDirector:
    jar = http.cookiejar.CookieJar()
    return urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))


def call(opener, base: str, path: str, payload: dict | None = None, timeout: float = 15):
    url = base.rstrip("/") + path
    data = None
    headers = {"Accept": "application/json"}
    if payload is not None:
        data = json.dumps(payload).encode()
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=data, headers=headers,
                                     method="POST" if data else "GET")
    with opener.open(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8") or "{}")


def main() -> int:
    parser = argparse.ArgumentParser(description="ServerPanel 长跑观察")
    parser.add_argument("--base", default="http://127.0.0.1:8787")
    parser.add_argument("--password", required=True)
    parser.add_argument("--username", default="")
    parser.add_argument("--minutes", type=float, default=60)
    parser.add_argument("--out", default="soak.csv")
    parser.add_argument("--interval", type=float, default=60)
    args = parser.parse_args()

    opener = make_opener()
    login = {"password": args.password}
    if args.username:
        login["username"] = args.username
    call(opener, args.base, "/api/auth/login", login)

    fields = ["ts", "minutes", "rss_mb", "fds", "threads", "children",
              "metrics_db_mb", "metrics_wal_mb", "tmp_mb", "loop_max_ms",
              "sessions", "terminal_active"]
    started = time.monotonic()
    rows = 0
    with open(args.out, "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields)
        writer.writeheader()

        # 轮询的接口 = 前端真实行为（2s 指标 / 6s 进程 / 4s 目录体积）
        tick = 0
        warned: set[int] = set()   # 同类 403 只提示一次，别把 stderr 刷满
        while (time.monotonic() - started) < args.minutes * 60:
            tick += 1
            for path in ("/api/system/metrics", "/api/processes?limit=100",
                         "/api/system/network", "/api/system/history?period=1h"):
                try:
                    call(opener, args.base, path, timeout=10)
                except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
                    print(f"[warn] {path}: {exc}", file=sys.stderr)
            # tick==1 先采一条基线：短跑（如 --minutes 0.5）在第一个采样点到来前
            # 就结束了，会得到"0 条样本"，看起来像脚本坏了
            if tick == 1 or tick % max(1, int(args.interval / 2)) == 0:
                try:
                    state = call(opener, args.base, "/api/panel/selfcheck")
                    writer.writerow({
                        "ts": int(time.time()),
                        "minutes": round((time.monotonic() - started) / 60, 1),
                        "rss_mb": state["process"]["rss_mb"],
                        "fds": state["process"]["fds"],
                        "threads": state["process"]["threads"],
                        "children": state["process"]["children"],
                        "metrics_db_mb": state["storage"]["metrics_db_mb"],
                        # WAL 才是增长的真正位置（主库要 checkpoint 后才涨），
                        # 2.1 迭代 E：原来只记主库，24KB 的库显示 0.0MB，
                        # 长跑时看不出"指标库其实在涨"
                        "metrics_wal_mb": state["storage"].get("metrics_wal_mb", 0.0),
                        "tmp_mb": state["storage"]["tmp_mb"],
                        "loop_max_ms": state["loop"]["max_ms"],
                        "sessions": state["sessions"],
                        "terminal_active": state["terminal"]["active"],
                    })
                    fh.flush()
                    rows += 1
                    print(f"[{rows}] t={round(time.monotonic() - started)}s "
                          f"rss={state['process']['rss_mb']}MB "
                          f"fds={state['process']['fds']} "
                          f"children={state['process']['children']}")
                except urllib.error.HTTPError as exc:
                    if exc.code == 403:
                        # 最常见的踩坑：公网模式下 selfcheck 返回 403，长跑白跑一场
                        if 403 not in warned:
                            warned.add(403)
                            print("[warn] selfcheck 403：面板处于公网模式，读不到自检快照。"
                                  "先执行 `serverpanel --enable-internal` 再重跑。",
                                  file=sys.stderr)
                    else:
                        print(f"[warn] selfcheck: {exc}", file=sys.stderr)
                except Exception as exc:  # 单次失败不该终止长跑
                    print(f"[warn] selfcheck: {exc}", file=sys.stderr)
            time.sleep(2)
    print(f"完成：{rows} 条样本 → {args.out}")
    with open(args.out, encoding="utf-8") as fh:
        return summarize(list(csv.DictReader(fh)), args.out)


def summarize(samples: list[dict], out: str) -> int:
    """首末对比 + 判定；疑似泄漏返回 1（夜间任务/CI 可直接据此报警）。

    判据刻意保守——真实泄漏的特征是"单调上涨且回不去"，不是抖动：
    - RSS 涨幅 < 10%；
    - fd 增量 ≤ 2（请求过程中偶尔多开一两个是正常的）；
    - 子进程峰值为 0（面板自己不该留下子进程）。
    """
    if len(samples) < 2:
        # 样本不足 = 长跑没跑成（最典型是公网模式下 selfcheck 403），
        # 必须以非零退出，否则夜间任务/CI 会把"什么都没测到"当成通过。
        print("  样本不足（<2），无法判定——请检查面板是否内网模式、selfcheck 是否可读",
              file=sys.stderr)
        return 1

    def num(row, key):
        try:
            return float(row.get(key) or 0)
        except (TypeError, ValueError):
            return 0.0

    first, last = samples[0], samples[-1]
    rss0, rss1 = num(first, "rss_mb"), num(last, "rss_mb")
    fd0, fd1 = num(first, "fds"), num(last, "fds")
    child_peak = max(num(r, "children") for r in samples)
    growth = (rss1 - rss0) / max(rss0, 0.1) * 100
    stable = growth < 10 and (fd1 - fd0) <= 2 and child_peak == 0

    print(f"  RSS  {rss0:.1f} → {rss1:.1f} MB（{growth:+.1f}%）")
    print(f"  fd   {fd0:.0f} → {fd1:.0f}（{fd1 - fd0:+.0f}）")
    # 指标库要把 WAL 一起看：WAL 模式下主库要 checkpoint 后才涨，
    # 只盯主库会得出"指标库没在涨"的错误结论（2.1 迭代 E）。
    print(f"  指标库 {num(first, 'metrics_db_mb'):.1f} → {num(last, 'metrics_db_mb'):.1f} MB"
          f"（WAL {num(first, 'metrics_wal_mb'):.1f} → {num(last, 'metrics_wal_mb'):.1f} MB）")
    print(f"  子进程峰值 {child_peak:.0f}")
    print(f"  结论：{'稳定' if stable else '疑似泄漏，请检查 ' + out}")
    return 0 if stable else 1


if __name__ == "__main__":
    raise SystemExit(main())
