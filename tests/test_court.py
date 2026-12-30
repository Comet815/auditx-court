#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""court.py 的最小回归：仓库进 → 块出 → index.json 对得上。

只钉一件事：court 不会把「切不开」和「审过了」混在一起——
每个文件都有 rc 与块数记录，未解析/跳过都落进 totals。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent


def run(cmd, cwd=None):
    return subprocess.run(cmd, cwd=cwd or ROOT, capture_output=True, text=True)


def check(name: str, cond: bool, detail: str = ""):
    print(f"  {'OK' if cond else 'FAIL'} {name}" + ("" if cond else f" — {detail}"))
    return cond


def main() -> int:
    ok = True
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        src = td / "repo"
        src.mkdir()
        (src / "a.py").write_text(
            "def add(a, b):\n    return a + b\n", encoding="utf-8")
        (src / "b.js").write_text(
            "export function sub(a, b) {\n  return a - b;\n}\n", encoding="utf-8")
        (src / "c.ts").write_text(
            "interface Box<out T> { value: T }\n", encoding="utf-8")  # grammar 缺语法
        out = td / "case"

        r = run([sys.executable, str(ROOT / "court.py"), str(src),
                 "--out", str(out)])
        ok &= check("运行退出码 0", r.returncode == 0,
                    f"rc={r.returncode} {r.stderr[-200:]}")
        idx_p = out / "index.json"
        ok &= check("index.json 存在", idx_p.exists())
        if idx_p.exists():
            idx = json.loads(idx_p.read_text(encoding="utf-8"))
            by = {f["file"]: f for f in idx["files"]}
            ok &= check("三个文件都进了案", set(by) == {"a.py", "b.js", "c.ts"},
                        str(sorted(by)))
            ok &= check("py 切出块", by["a.py"]["blocks"] >= 1, str(by["a.py"]))
            ok &= check("js 切出块", by["b.js"]["blocks"] >= 1, str(by["b.js"]))
            ok &= check("ts 语法不支持时整块 + unparsed 标记",
                        by["c.ts"]["blocks"] == 1
                        and by["c.ts"]["unparsed"] == "parse_error",
                        str(by["c.ts"]))
            ok &= check("totals 与明细对得上",
                        idx["totals"]["blocks"] == sum(f["blocks"] for f in idx["files"]))
            ok &= check("块文件真的落盘",
                        any((out / f["chunk_dir"]).glob("chunk_*.py")
                            for f in idx["files"]))

        # 开庭路径用 mock 跑：不碰网络，只验「块→席位→findings/日志」这段管子
        out2 = td / "case2"
        env = dict(os.environ, COURT_MOCK="1")
        r = subprocess.run(
            [sys.executable, str(ROOT / "court.py"), str(src),
             "--out", str(out2), "--seats", str(ROOT / "seats.example.json"),
             "--limit", "3"],
            capture_output=True, text=True, env=env)
        ok &= check("mock 开庭退出码 0", r.returncode == 0,
                    f"rc={r.returncode} {r.stderr[-200:]}")
        ok &= check("findings.jsonl 产出", (out2 / "findings.jsonl").exists())
        log_lines = ((out2 / "seat_log.jsonl").read_text(encoding="utf-8").splitlines()
                     if (out2 / "seat_log.jsonl").exists() else [])
        ok &= check("seat_log 有调用记录（respect --limit）",
                    0 < len(log_lines) <= 3, f"lines={len(log_lines)}")

        # 扫描证据只喂安全席；且重跑不许把 materials 清掉
        mat = out2 / "materials"
        mat.mkdir(exist_ok=True)
        (mat / "scanner.json").write_text(json.dumps(
            {"a.py": [{"tool": "semgrep", "rule": "r1", "line": 1,
                       "message": "x", "severity": "ERROR"}]}), encoding="utf-8")
        r = subprocess.run(
            [sys.executable, str(ROOT / "court.py"), str(src),
             "--out", str(out2), "--seats", str(ROOT / "seats.example.json")],
            capture_output=True, text=True, env=env)
        ok &= check("重跑保留 materials/", (mat / "scanner.json").exists())
        fed = {}
        for line in (out2 / "seat_log.jsonl").read_text(encoding="utf-8").splitlines():
            rec = json.loads(line)
            fed[rec["seat"]] = fed.get(rec["seat"], 0) + rec.get("fed", 0)
        ok &= check("扫描证据只喂安全席",
                    fed.get("security", 0) >= 1
                    and fed.get("robustness", 0) == 0
                    and fed.get("simplicity", 0) == 0, str(fed))

    # 块级缓存：同一块 + 同一模型 + 同一技能只调一次（重跑不重复付费）
    import sys as _sys
    _sys.path.insert(0, str(ROOT))
    import seats as seats_mod
    cache_dir = Path(tempfile.mkdtemp())
    os.environ["COURT_CACHE"] = str(cache_dir)
    calls = []
    orig = seats_mod.call_model

    def fake_call(seat, system, user, timeout=180):
        calls.append(1)
        return {"text": "[]", "usage": {"prompt_tokens": 1}, "ms": 1}

    seats_mod.call_model = fake_call
    try:
        seat = {"name": "t", "base_url": "http://x", "model": "m",
                "key_env": "X", "temperature": 0.1}
        r1 = seats_mod._seat_call(seat, None, "a.py", "blk", "x = 1\n", (1, 1), [])
        r2 = seats_mod._seat_call(seat, None, "a.py", "blk", "x = 1\n", (1, 1), [])
    finally:
        seats_mod.call_model = orig
        os.environ.pop("COURT_CACHE", None)
    ok &= check("缓存生效：同输入第二次不再调用模型",
                r1.get("cached") is False and r2.get("cached") is True
                and len(calls) == 1, f"calls={len(calls)} r1={r1.get('cached')} r2={r2.get('cached')}")
    print("全过" if ok else "有失败")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
