#!/usr/bin/env python3
"""run_court_chain.py — 法院一键入口：court.py 开庭 → seal_court_case.py 封存。

串联口径按 auditx-court 的 CLI 契约：

  python run_court_chain.py <仓库> --out <案卷目录> --sealed-out <封存目录> \
      --seats <seats.json> --court <auditx-court 目录> \
      --core <auditx-core 目录> --verifier <auditx-verifier 目录> \
      [--only "子串1,子串2"] [--workers 6] [--max-lines 160] \
      [--bridge <bridge 目录>] [--allow-chunker-errors]

行为：
- 预检（不花钱）：seats 文件可读；各席 key_env 在当前进程环境里存在
  （只报缺哪个变量名，绝不打印值）；bridge 目录有 chunk_js.py；
  court.py / seal_court_case.py 在位。任一不过，退出码 2，不开庭。
- 开庭：court.py 原样调用，环境透传（key 只经进程环境进子进程）。
  rc=2 → 按法院口径报源/bridge/seats 问题并停；rc=1 → 有 chunker 异常，
  读 index.json 的 totals 报数并停（--allow-chunker-errors 才继续）。
- 产物核对：index/findings/seat_log/verdict 必须在；指控 0 条 →
  「正常收工，无可封存」作成功无操作结束（退出码 0 并明示）；
  有指控但缺 adjudicated.jsonl → 报错停（未质证不封存）。
- 封存：调 seal_court_case.py（与本脚本同目录），其退出码 0/3/其他
  分别映射为 成功 / 无可封存 / 失败；成功后回读 run_summary.json 报数。
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def run(cmd: list[str], env: dict | None = None) -> int:
    print("+ " + " ".join(str(c) for c in cmd))
    return subprocess.run([str(c) for c in cmd], env=env).returncode


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="法院一键：开庭 → 封存 → 验证")
    ap.add_argument("source", help="被审仓库")
    ap.add_argument("--out", required=True, help="案卷目录（court.py --out）")
    ap.add_argument("--sealed-out", required=True, help="封存输出目录")
    ap.add_argument("--seats", required=True, help="seats.json 路径")
    ap.add_argument("--court", required=True, help="auditx-court 目录")
    ap.add_argument("--core", required=True, help="auditx-core 目录")
    ap.add_argument("--verifier", required=True, help="auditx-verifier 目录")
    ap.add_argument("--bridge", help="auditx-ocr-bridge 目录（或环境变量 AUDITX_BRIDGE）")
    ap.add_argument("--only", help="透传 court.py --only")
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--max-lines", type=int, default=160)
    ap.add_argument("--allow-chunker-errors", action="store_true",
                    help="court rc=1（有 chunker 异常）时仍继续封存")
    args = ap.parse_args(argv)

    court = Path(args.court).resolve()
    seats_p = Path(args.seats).resolve()
    seal = HERE / "seal_court_case.py"

    # ── 预检 ────────────────────────────────────────────────────
    problems: list[str] = []
    seats: list[dict] = []
    if not (court / "court.py").is_file():
        problems.append(f"找不到 court.py: {court}")
    if not seal.is_file():
        problems.append(f"找不到 seal_court_case.py: {seal}")
    if not seats_p.is_file():
        problems.append(f"找不到 seats 文件: {seats_p}")
    else:
        try:
            seats = json.loads(seats_p.read_text(encoding="utf-8")).get("seats", [])
        except (ValueError, OSError) as e:
            problems.append(f"seats 文件读不了: {e}")
    missing_env = sorted({s["key_env"] for s in seats
                           if s.get("key_env") and s["key_env"] not in os.environ})
    if missing_env:
        problems.append("环境缺 key 变量（只报名字）: " + ", ".join(missing_env))
    bridge = Path(args.bridge).resolve() if args.bridge else \
        Path(os.environ.get("AUDITX_BRIDGE", court.parent / "auditx-ocr-bridge"))
    if not (bridge / "chunk_js.py").is_file():
        problems.append(f"bridge 不合规（缺 chunk_js.py）: {bridge}")
    if problems:
        for p in problems:
            print("✗ 预检不过: " + p, file=sys.stderr)
        return 2
    print(f"[预检] 通过：{len(seats)} 席，key 变量齐，bridge={bridge}")

    # ── 开庭 ────────────────────────────────────────────────────
    env = dict(os.environ, AUDITX_BRIDGE=str(bridge))
    cmd = [sys.executable, court / "court.py", args.source,
           "--out", args.out, "--seats", str(seats_p),
           "--workers", str(args.workers), "--max-lines", str(args.max_lines)]
    if args.only:
        cmd += ["--only", args.only]
    rc = run(cmd, env=env)
    case = Path(args.out)
    if rc == 2:
        print("✗ court.py rc=2：源不存在 / bridge / seats 问题，已停", file=sys.stderr)
        return 2
    if rc == 1:
        totals = {}
        if (case / "index.json").is_file():
            totals = json.loads((case / "index.json").read_text(
                encoding="utf-8")).get("totals", {})
        print(f"⚠ court.py rc=1：chunker 异常 {totals.get('chunker_error', '?')} 个")
        if not args.allow_chunker_errors:
            print("✗ 案卷不完整，拒绝封存（--allow-chunker-errors 可放行）",
                  file=sys.stderr)
            return 1
    elif rc != 0:
        print(f"✗ court.py 异常退出 rc={rc}", file=sys.stderr)
        return rc

    # ── 产物核对 ────────────────────────────────────────────────
    for name in ("index.json", "findings.jsonl", "seat_log.jsonl", "verdict.md"):
        if not (case / name).is_file():
            print(f"✗ 开庭产物缺 {name}，拒绝封存", file=sys.stderr)
            return 1
    n_findings = sum(1 for l in (case / "findings.jsonl").read_text(
        encoding="utf-8").splitlines() if l.strip())
    if n_findings == 0:
        print("○ 本案 0 条指控，法院正常收工，无可封存。一键链正常结束。")
        return 0
    if not (case / "adjudicated.jsonl").is_file():
        print("✗ 有指控但缺 adjudicated.jsonl（未质证），拒绝封存", file=sys.stderr)
        return 1
    print(f"[开庭] 产物齐：指控 {n_findings} 条，已质证")

    # ── 封存 ────────────────────────────────────────────────────
    rc = run([sys.executable, seal, str(case), "--out", args.sealed_out,
              "--core", args.core, "--verifier", args.verifier])
    if rc == 3:
        print("○ 封存侧判无可封存（0 条），一键链正常结束。")
        return 0
    if rc != 0:
        print(f"✗ 封存失败 rc={rc}", file=sys.stderr)
        return rc
    summary_p = Path(args.sealed_out) / "run_summary.json"
    if summary_p.is_file():
        s = json.loads(summary_p.read_text(encoding="utf-8"))
        led = s.get("ledger", {})
        print(f"[完成] {s.get('case_id')}：{led.get('events')} 事件 / "
              f"{led.get('findings')} 指控，冻结 {s.get('release')}，"
              f"验证退出码 {s.get('verify', {}).get('returncode')}")
    return 0


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    sys.exit(main())
