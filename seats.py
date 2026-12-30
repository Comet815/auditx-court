#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""seats.py — 三席开庭：块进来，findings 出去。

每个席位 = 一个 OpenAI 兼容端点 + 一份技能文本（纯文本规则，可审计可分享）。
席位之间靠上下文隔离保盲审：同一块进，各席看不到彼此的结论。

用法（由 court.py 调用，也可单独跑）：
    python seats.py <案目录> --seats seats.json [--limit N]

产出：
    <案目录>/findings.jsonl   每行一条指控（含席位、位置、证据、建议）
    <案目录>/seat_log.jsonl   每次调用的元信息（模型、耗时、token、原始返回长度）

环境变量：每个席位一个 key，默认从配置里的 key_env 读；
COURT_MOCK=1 时不调模型、用固定假结论（只为验证管线）。
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

DEFAULT_SKILL = """你是审查庭的一个席位。只做一件事：在当前代码块里找**你这一席负责**的缺陷。

规则：
1. 只报你能在这个块里指出具体位置的问题；没有就返回空数组。
2. 每条必须有：claim（一句话指控）、severity（BLOCKER/MAJOR/MINOR/INFO）、
   line（**源文件行号**，本块覆盖的源行范围见上方）、evidence（引用触发问题的原文片段，逐字）、
   suggestion（一句改法）。
3. 不确定就降级或不要报。宁可漏，不许编。

只输出 JSON 数组，不要 Markdown、不要解释。格式：
[{"claim":"...","severity":"MAJOR","line":12,"evidence":"...","suggestion":"..."}]
"""


def load_seats(path: Path) -> list[dict]:
    cfg = json.loads(path.read_text(encoding="utf-8"))
    seats = cfg["seats"]
    if not isinstance(seats, list) or not seats:
        raise ValueError("seats 至少一个")
    return seats


def skill_text(seat: dict, skills_dir: Path | None) -> str:
    if skills_dir:
        p = skills_dir / f"{seat['name']}.md"
        if p.exists():
            return p.read_text(encoding="utf-8")
    return seat.get("skill") or DEFAULT_SKILL


def call_model(seat: dict, system: str, user: str, timeout: int = 180) -> dict:
    """OpenAI 兼容 /chat/completions。返回 {"text":..., "usage":..., "ms":...}。"""
    key_env = seat.get("key_env", "")
    key = os.environ.get(key_env, "")
    if not key:
        raise RuntimeError(f"席位 {seat['name']}: 环境变量 {key_env or '<key_env 未配>'} 为空")
    base = seat["base_url"].rstrip("/")
    body = {
        "model": seat["model"],
        "messages": [{"role": "system", "content": system},
                     {"role": "user", "content": user}],
        "temperature": seat.get("temperature", 0.2),
    }
    req = urllib.request.Request(
        f"{base}/chat/completions",
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json",
                 "Authorization": f"Bearer {key}"},
        method="POST")
    t0 = time.time()
    last = None
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            break
        except urllib.error.HTTPError as exc:
            # 把服务端的错误体带出来，否则只有 400/429 根本没法查
            detail = ""
            try:
                detail = exc.read().decode("utf-8", "replace")[:300]
            except OSError:
                pass
            last = f"HTTP {exc.code}: {detail}"
            if exc.code in (429, 500, 502, 503, 504) and attempt < 2:
                time.sleep(3 * (attempt + 1))
                t0 = time.time()
                continue
            raise RuntimeError(last) from exc
    else:
        raise RuntimeError(last or "调用失败")
    text = (data.get("choices") or [{}])[0].get("message", {}).get("content", "") or ""
    return {"text": text, "usage": data.get("usage") or {},
            "ms": int((time.time() - t0) * 1000)}


def _line_start(rec: dict) -> int | None:
    """席位技能写的是 "lines":"起-止"；兼容整数 line。"""
    v = rec.get("lines")
    if isinstance(v, str) and v.strip():
        head = v.strip().split("-")[0].strip()
        if head.isdigit():
            return int(head)
    v = rec.get("line")
    if isinstance(v, int):
        return v
    if isinstance(v, str) and v.strip().isdigit():
        return int(v.strip())
    return None


def parse_findings(text: str) -> list[dict]:
    """三份技能的输出格式：每条一行 JSON（也兼容一个 JSON 数组）。"""
    s = text.strip()
    if not s:
        return []
    # 整段是数组的写法
    if s.startswith("["):
        i, j = s.find("["), s.rfind("]")
        try:
            got = json.loads(s[i:j + 1]) if j > i else []
        except ValueError:
            got = []
        if isinstance(got, list):
            return [f for f in got if isinstance(f, dict)]
    # 一行一条
    out = []
    for line in s.splitlines():
        line = line.strip().rstrip(",").rstrip(";")
        if not line.startswith("{"):
            continue
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if isinstance(rec, dict):
            out.append(rec)
    return out


def block_prompt(rel_file: str, chunk_rel: str, n_lines: int, body: str,
                 evidence: list[dict] | None = None,
                 start_line: int = 1) -> str:
    head = (f"文件：{rel_file}\n块：{chunk_rel}（本块 {n_lines} 行，"
            f"源行 {start_line}–{start_line + n_lines - 1}）\n")
    ev = ""
    if evidence:
        lines = []
        for e in evidence:
            local = e["line"] - start_line + 1
            lines.append(f"- 源行 {e['line']}（块内第 {local} 行）"
                         f"[{e.get('tool', '?')}/{e.get('rule') or '-'}] "
                         f"{e.get('message', '')}（{e.get('severity', '-')}）")
        ev = ("\n下面是确定性扫描器的证据。你只对这些做**质证**："
              "判断它成立不成立、影响多大，不要另找别的问题。\n"
              + "\n".join(lines) + "\n")
    return head + ev + f"```\n{body}\n```\n"


def load_scanner(case_dir: Path, materials: Path | None) -> dict:
    """materials/scanner.json：{相对路径: [证据...]}，没有就返回空。"""
    p = (materials or case_dir / "materials") / "scanner.json"
    if not p.exists():
        return {}
    try:
        got = json.loads(p.read_text(encoding="utf-8"))
    except ValueError:
        return {}
    return got if isinstance(got, dict) else {}


def block_spans(chunk_dir: Path) -> dict:
    """块文件名 → (start_line, end_line)，从该文件的 manifest 读。"""
    man_p = chunk_dir / "manifest.json"
    if not man_p.exists():
        return {}
    try:
        man = json.loads(man_p.read_text(encoding="utf-8"))
    except ValueError:
        return {}
    return {c["file"]: (c["start_line"], c["end_line"]) for c in man.get("chunks", [])}


def evidence_for(scanner: dict, rel_file: str,
                 span: tuple[int, int] | None) -> list[dict]:
    if not span:
        return []
    s, e = span
    return [x for x in scanner.get(rel_file, [])
            if isinstance(x, dict) and isinstance(x.get("line"), int)
            and s <= x["line"] <= e]


def _cache_dir() -> Path:
    env = os.environ.get("COURT_CACHE")
    return Path(env).expanduser() if env else Path.home() / ".court-cache"


def _cache_key(seat: dict, system: str, user: str) -> str:
    import hashlib
    h = hashlib.sha256()
    for part in (seat.get("base_url", ""), seat.get("model", ""),
                 str(seat.get("temperature")), system, user):
        h.update(part.encode("utf-8"))
        h.update(b"\x00")
    return h.hexdigest()


def call_cached(seat: dict, system: str, user: str,
                timeout: int = 300) -> dict:
    """带本地缓存的单次调用（质证轮也走这里，重跑不再付费）。"""
    ck = _cache_key(seat, system, user)
    cache_p = _cache_dir() / f"{ck}.json"
    if cache_p.exists():
        try:
            got = json.loads(cache_p.read_text(encoding="utf-8"))
            return {"text": got["text"], "usage": got.get("usage") or {},
                    "ms": 0, "cached": True}
        except (OSError, ValueError, KeyError):
            pass
    out = call_model(seat, system, user, timeout=timeout)
    try:
        cache_p.parent.mkdir(parents=True, exist_ok=True)
        cache_p.write_text(json.dumps({"text": out["text"],
                                       "usage": out["usage"],
                                       "model": seat["model"]},
                                      ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass
    out["cached"] = False
    return out


def _seat_call(seat: dict, skills_dir: Path | None, rel_file: str,
               block_name: str, body: str, span, ev: list[dict],
               gate=None) -> dict:
    """一次席位调用。返回统一记录；失败也返回记录（带 error），不抛。

    gate 是按厂商的并发闸（moonshot 的 kimi 限 1 并发，硬撞只会 429）。
    命中本地缓存就不发请求——重跑同一块不再重复付费。
    """
    if os.environ.get("COURT_MOCK") == "1":
        return {"seat": seat["name"], "file": rel_file, "block": block_name,
                "text": "[]", "usage": {}, "ms": 0, "fed": len(ev), "cached": False}
    system = skill_text(seat, skills_dir)
    user = block_prompt(rel_file, block_name, len(body.splitlines()), body,
                        ev, span[0] if span else 1)
    try:
        if gate is not None:
            with gate:
                out = call_cached(seat, system, user,
                                  int(seat.get("timeout", 300)))
        else:
            out = call_cached(seat, system, user,
                              int(seat.get("timeout", 300)))
        return {"seat": seat["name"], "file": rel_file, "block": block_name,
                "text": out["text"], "usage": out["usage"], "ms": out["ms"],
                "fed": len(ev), "cached": out["cached"]}
    except (RuntimeError, urllib.error.URLError, TimeoutError, OSError,
            ValueError) as exc:
        return {"seat": seat["name"], "file": rel_file, "block": block_name,
                "error": str(exc)[:300], "fed": len(ev), "cached": False}


def run(case_dir: Path, seats: list[dict], skills_dir: Path | None,
        limit: int | None = None, materials: Path | None = None,
        workers: int = 6) -> dict:
    from concurrent.futures import ThreadPoolExecutor, as_completed

    index = json.loads((case_dir / "index.json").read_text(encoding="utf-8"))
    scanner = load_scanner(case_dir, materials)
    findings_p = case_dir / "findings.jsonl"
    log_p = case_dir / "seat_log.jsonl"
    cov_p = case_dir / "coverage.jsonl"
    dfr_p = case_dir / "deferrals.txt"

    tasks = []
    for row in index["files"]:
        chunk_dir = case_dir / row["chunk_dir"]
        if not chunk_dir.exists():
            continue
        spans = block_spans(chunk_dir)
        for block in sorted(chunk_dir.glob("chunk_*")):
            body = block.read_text(encoding="utf-8", errors="replace")
            span = spans.get(block.name)
            for seat in seats:
                ev = evidence_for(scanner, row["file"],
                                  span) if seat.get("evidence") else []
                tasks.append((seat, row, block.name, body, span, ev))
                if limit is not None and len(tasks) >= limit:
                    break
            if limit is not None and len(tasks) >= limit:
                break
        if limit is not None and len(tasks) >= limit:
            break

    calls = kept = 0
    with findings_p.open("w", encoding="utf-8") as fout, \
         log_p.open("w", encoding="utf-8") as log, \
         cov_p.open("w", encoding="utf-8") as cov, \
         dfr_p.open("w", encoding="utf-8") as dfr:
        with ThreadPoolExecutor(max_workers=max(1, workers)) as ex:
            # 每个厂商一条闸：配置里 concurrency 默认 workers，moonshot 必须 1
            from threading import Semaphore
            gates = {s["name"]: Semaphore(max(1, s.get("concurrency", workers)))
                     for s in seats}
            futs = [ex.submit(_seat_call, t[0], skills_dir, t[1]["file"],
                              t[2], t[3], t[4], t[5], gates[t[0]["name"]])
                    for t in tasks]
            for fut in as_completed(futs):
                res = fut.result()
                calls += 1
                if res.get("error"):
                    log.write(json.dumps({"seat": res["seat"], "file": res["file"],
                                          "block": res["block"],
                                          "error": res["error"]},
                                         ensure_ascii=False) + "\n")
                    log.flush()
                    continue
                text = res["text"]
                got = parse_findings(text)
                found = [f for f in got if f.get("claim")]
                for f in got:
                    if f.get("coverage") and not f.get("claim"):
                        cov.write(json.dumps({"seat": res["seat"],
                                              "file": res["file"],
                                              "coverage": f["coverage"]},
                                             ensure_ascii=False) + "\n")
                for f in found:
                    f.update({"seat": res["seat"], "model": next(
                        s["model"] for s in seats if s["name"] == res["seat"]),
                        "file": f.get("file") or res["file"],
                        "block": res["block"],
                        "line": _line_start(f),
                        "evidence_fed": res["fed"]})
                    fout.write(json.dumps(f, ensure_ascii=False) + "\n")
                    kept += 1
                for line_txt in text.splitlines():
                    s = line_txt.strip()
                    if s.startswith("搁置"):
                        dfr.write(f"{res['seat']} | {res['file']} | {s}\n")
                log.write(json.dumps({"seat": res["seat"], "file": res["file"],
                                      "block": res["block"], "ms": res["ms"],
                                      "usage": res["usage"], "fed": res["fed"],
                                      "raw_len": len(text), "kept": len(got),
                                      "cached": res.get("cached", False)},
                                     ensure_ascii=False) + "\n")
                for fh in (fout, log, cov, dfr):
                    fh.flush()
    return {"calls": calls, "findings": kept, "evidence": sum(
        len(v) for v in scanner.values()) if scanner else 0}


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("case")
    ap.add_argument("--seats", required=True)
    ap.add_argument("--skills-dir")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--materials", help="materials 目录（默认 <案目录>/materials）")
    a = ap.parse_args()
    res = run(Path(a.case), load_seats(Path(a.seats)),
              Path(a.skills_dir) if a.skills_dir else None, a.limit,
              Path(a.materials) if a.materials else None)
    print(f"开庭：{res['calls']} 次调用，{res['findings']} 条指控，"
          f"喂了 {res['evidence']} 条扫描证据")



