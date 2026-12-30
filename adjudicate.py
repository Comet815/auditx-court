#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""adjudicate.py — 质证轮：同一块上的多项指控，由仲裁席逐条定稿。

为什么要有它：三席各报各的，同一处会被报两三次、也有站不住的。质证轮只做三件事：
维持 / 驳回 / 合并重复（可顺带调严重度）。依据只有原文，不许凭空说。

用法（court.py --seats 之后自动跑；也可单独）：
    python adjudicate.py <案目录> --seats seats.json [--arbiter security]

产出：<案目录>/adjudicated.jsonl —— 每条原指控 + ruling + final_severity + reason
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import seats as seats_mod  # noqa: E402

ARBITER_SKILL = """你是审查庭的仲裁席。下面是**同一个代码块**和若干条针对它的指控。
逐条裁定，只凭这段原文，不许假设材料里没有的东西。

对每条指控给出：
- ruling：sustain（成立）/ overrule（不成立）/ merge（与另一条重复，并入那条）
- severity：sustain 时给最终严重度（BLOCKER/MAJOR/MINOR/INFO）
- reason：一句话理由，必须引用原文（命令行号）
merge 时另给 into：并入的指控编号。

判据：
- 指控要求的证据在原文里找不到 → overrule
- 若附有「扫描证据」一节：那是确定性扫描的事实清单（非席位意见），可用来核对指控提到的跨块事实；扫描未命中不等于问题不存在，不许仅凭未命中驳回
- 同一处问题被多条指控说中（措辞不同）→ 保留最准确那条，其余 merge
- 严重度按「对人/数据后果」定，不按写法好看

只输出一行一条 JSON，不要解释：
{"id":1,"ruling":"sustain","severity":"MAJOR","reason":"..."}
"""


def _load_findings(case_dir: Path) -> list[dict]:
    p = case_dir / "findings.jsonl"
    if not p.exists():
        return []
    out = []
    for line in p.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if isinstance(rec, dict) and rec.get("claim"):
            out.append(rec)
    return out


def _load_scanner_evidence(case_dir: Path) -> dict[str, list[dict]]:
    """materials/scanner-evidence.jsonl（tools/build_materials.py 生成）按文件索引；缺失返回空。"""
    p = case_dir / "materials" / "scanner-evidence.jsonl"
    by_file: dict[str, list[dict]] = {}
    if not p.exists():
        return by_file
    for line in p.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if isinstance(rec, dict) and rec.get("file"):
            by_file.setdefault(rec["file"], []).append(rec)
    return by_file


def _block_text(case_dir: Path, file: str, block: str) -> str:
    index = json.loads((case_dir / "index.json").read_text(encoding="utf-8"))
    row = next((r for r in index["files"] if r["file"] == file), None)
    if not row:
        return ""
    p = case_dir / row["chunk_dir"] / block
    return p.read_text(encoding="utf-8", errors="replace") if p.exists() else ""


def run(case_dir: Path, seats: list[dict], arbiter_name: str | None = None,
        skills_dir: Path | None = None, timeout: int = 300,
        workers: int = 6) -> dict:
    from concurrent.futures import ThreadPoolExecutor, as_completed

    findings = _load_findings(case_dir)
    if not findings:
        return {"groups": 0, "sustained": 0, "overruled": 0, "merged": 0}

    arbiter = next((s for s in seats if s["name"] == arbiter_name), seats[0])
    scanner_hits = _load_scanner_evidence(case_dir)
    groups: dict[tuple[str, str], list[dict]] = {}
    for i, f in enumerate(findings, 1):
        f["_id"] = i
        groups.setdefault((f.get("file", ""), f.get("block", "")), []).append(f)

    def judge(kv):
        (file, block), items = kv
        body = _block_text(case_dir, file, block)
        claims = "\n".join(
            f'#{f["_id"]} [{f.get("seat")}/{f.get("severity")}] '
            f'L{f.get("lines") or f.get("line")} {f.get("claim")}'
            for f in items)
        user = (f"文件：{file}\n块：{block}\n```\n{body}\n```\n\n"
                f"指控：\n{claims}\n")
        hits = scanner_hits.get(file) or []
        if hits:
            ev = "\n".join(
                f'- L{h["line"]} [{h["pattern"]}] {h["quote"]}' for h in hits)
            user += f"\n扫描证据（确定性扫描，非席位意见）：\n{ev}\n"
        rulings = {}
        try:
            res = seats_mod.call_cached(arbiter, ARBITER_SKILL, user, timeout)
            for r in seats_mod.parse_findings(res["text"]):
                if isinstance(r.get("id"), int):
                    rulings[r["id"]] = r
        except Exception as exc:  # 裁定失败→保守：全部维持原判
            print(f"! 质证失败（{file}:{block}）：{str(exc)[:100]}，按原判维持",
                  file=sys.stderr)
        return items, rulings

    out_p = case_dir / "adjudicated.jsonl"
    stat = {"groups": len(groups), "sustained": 0, "overruled": 0, "merged": 0}
    with out_p.open("w", encoding="utf-8") as out:
        with ThreadPoolExecutor(max_workers=max(1, workers)) as ex:
            for fut in as_completed([ex.submit(judge, kv) for kv in groups.items()]):
                items, rulings = fut.result()
                for f in items:
                    r = rulings.get(f["_id"])
                    ruling = r.get("ruling") if r else "sustain"
                    rec = dict(f)
                    rec["ruling"] = (ruling if ruling in ("sustain", "overrule", "merge")
                                     else "sustain")
                    rec["final_severity"] = (
                        r.get("severity") if r and rec["ruling"] == "sustain"
                        else (f.get("severity") if rec["ruling"] == "sustain" else "INFO"))
                    rec["reason"] = (r or {}).get("reason", "未裁定，按原判")
                    if rec["ruling"] == "merge" and r and isinstance(r.get("into"), int):
                        rec["into"] = r["into"]
                    if rec["ruling"] == "sustain":
                        stat["sustained"] += 1
                    elif rec["ruling"] == "overrule":
                        stat["overruled"] += 1
                    else:
                        stat["merged"] += 1
                    out.write(json.dumps(rec, ensure_ascii=False) + "\n")
                out.flush()
    return stat


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("case")
    ap.add_argument("--seats", required=True)
    ap.add_argument("--arbiter", default=None)
    a = ap.parse_args()
    st = run(Path(a.case), seats_mod.load_seats(Path(a.seats)), a.arbiter)
    print(f"质证：{st['groups']} 组 · 维持 {st['sustained']} · "
          f"驳回 {st['overruled']} · 合并 {st['merged']}")

