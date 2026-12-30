#!/usr/bin/env python3
"""seal_court_case.py — 法院开庭产物 → 签名账本封存（账本接入）+ 验证 + 裁决书渲染。

法院（auditx-court）的开庭编排产物止于 findings.jsonl / adjudicated.jsonl /
verdict.md，没有进 auditx-core 的哈希链账本，也没过包外验证器。本脚本把一份
已开庭的案件目录按 auditx-core 的 review-ledger/0.5 格式封存：

  CASE_OPEN（带被审文件清单）→ SEAT_GRANTED ×3 → FINDING ×N → SCAN_DONE
  → VERDICT ×N（质证裁定）→ CASE_FROZEN

封存后用公开 auditx-verifier 复跑 V1–V11，再用 auditx-core 的
render_verdict.py 从账本渲染裁决书。只编排已有组件，不复制其逻辑；
签名用一次性 Ed25519 密钥（与 run_ocr_chain.py 全链路同一口径），
案内只留 pubkey.pem。

输入案件目录（法院产物，口径见 auditx-court 的 CLI 接线约定）：
  findings.jsonl     原始席位指控（写入序是并发完成序，不作序号用）
  adjudicated.jsonl  质证后裁定：_id = findings 的 1 基行号，对齐只认 _id；
                     ruling ∈ {sustain, overrule, merge}，merge 带 into，
                     其 final_severity 是占位 INFO、不是降级
  seat_log.jsonl     席位调用日志
  coverage.jsonl     各席覆盖说明（可缺）
  verdict.md         法院原裁决书（可缺，作原样附件）
  index.json         {source, files:[{file, chunk_dir}]} 索引

被审原件：优先按 index.json 的 source（或 --artifact-root）从原仓库取
原字节；原件不可达时才退回 whole 整块重组，任一文件不是单块 whole
即明确拒绝（普通多块文件的块字节 != 源字节，不许猜）。

边界：0 条指控时法院不生成 adjudicated.jsonl 且 rc=0——本脚本识别为
「无可封存」并以退出码 3 退出，不当故障；有指控但缺 adjudicated
（未质证）以退出码 2 拒绝。

维度映射（法院席位 → 账本维度，封存时的建模决定，写在此处备查）：
  security → security；robustness → facts；simplicity → quality

放行结论规则：维持 BLOCKER/MAJOR 任一 → reject；仅维持 MINOR/INFO →
conditional；无维持 → pass。

用法：
  python seal_court_case.py <法院案件目录> --out <封存输出目录> \
      --core <auditx-core 目录> --verifier <auditx-verifier 目录> \
      [--case-id case-xxx]
输出目录须不存在或为空。法院原始产物整份复制进 original/ 子目录备查，
run_summary.json 记录来源、封存时间与上述建模决定。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

SEAT_DIMENSION = {"security": "security", "robustness": "facts",
                  "simplicity": "quality"}

# 账本 seat_id 须合 schema 的 ^S-[A-Z0-9]{1,8}$ 格式；法院席位名是角色名，
# 封存时映射为账本席位号，映射关系写进 run_summary 备查。
SEAT_LEDGER_ID = {"security": "S-SEC1", "robustness": "S-ROB1",
                  "simplicity": "S-SIM1"}


def vendor_of(model: str) -> str:
    m = (model or "").lower()
    for prefix in ("deepseek", "qwen", "glm", "claude", "gpt"):
        if m.startswith(prefix):
            return prefix
    return "unknown"


def load_jsonl(p: Path) -> list[dict]:
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="法院案件 → 签名账本封存 + V1–V11 + 裁决书")
    ap.add_argument("case_dir", help="法院开庭产物目录")
    ap.add_argument("--out", required=True, help="封存输出目录（须不存在或为空）")
    ap.add_argument("--core", required=True, help="auditx-core 目录（提供 review_brain_v2 / render_verdict）")
    ap.add_argument("--verifier", required=True, help="auditx-verifier 目录")
    ap.add_argument("--case-id", help="账本 case_id（默认 case-court-<来源仓名>）")
    ap.add_argument("--artifact-root", help="被审原件根目录（默认取 index.json 的 source，原件优先于块重组）")
    args = ap.parse_args(argv)

    src = Path(args.case_dir).resolve()
    out = Path(args.out).resolve()
    core = Path(args.core).resolve()
    verifier = Path(args.verifier).resolve()
    errors = []
    for name in ("findings.jsonl", "seat_log.jsonl", "index.json"):
        if not (src / name).is_file():
            errors.append(f"缺法院产物: {name}")
    if not (core / "review_brain_v2.py").is_file():
        errors.append(f"找不到 auditx-core: {core}")
    if not (verifier / "verify_review_brain.py").is_file():
        errors.append(f"找不到 auditx-verifier: {verifier}")
    if out.exists() and any(out.iterdir()):
        errors.append(f"输出目录非空，拒绝覆盖: {out}")
    if errors:
        for e in errors:
            print("✗ " + e, file=sys.stderr)
        return 2

    sys.path.insert(0, str(core))
    from cryptography.hazmat.primitives.asymmetric import ed25519
    from review_brain_v2 import ReviewBrain, replay

    index = json.loads((src / "index.json").read_text(encoding="utf-8"))
    raw = load_jsonl(src / "findings.jsonl")
    seat_log = load_jsonl(src / "seat_log.jsonl")
    coverage = load_jsonl(src / "coverage.jsonl") if (src / "coverage.jsonl").is_file() else []

    # 边界（法院口径）：0 条指控时质证直接返回、不生成 adjudicated.jsonl，
    # court 仍 rc=0。封存侧显式识别为「无可封存」，退出码 3，不当故障吞掉。
    if not raw:
        print("○ 本案 0 条指控，无可封存（法院正常收工，判决书为空）。")
        return 3
    if not (src / "adjudicated.jsonl").is_file():
        print("✗ 有指控但缺 adjudicated.jsonl（未质证的产物，如 --no-adjudicate），拒绝封存",
              file=sys.stderr)
        return 2
    adj = load_jsonl(src / "adjudicated.jsonl")

    # 对齐只认 _id：adjudicated 的 _id 就是 findings.jsonl 的 1 基行号。
    # 顺序（并发完成序）与 (seat,file,line) 键都不可靠（全量案有重复键）。
    if len(adj) != len(raw):
        print("✗ 质证结果与原始指控条数不一致，拒绝封存", file=sys.stderr)
        return 1
    by_id = {a["_id"]: a for a in adj}
    if set(by_id) != set(range(1, len(raw) + 1)):
        print("✗ adjudicated 的 _id 不连续，拒绝封存", file=sys.stderr)
        return 1
    pairs: list[tuple[dict, dict]] = [(r, by_id[i]) for i, r in enumerate(raw, 1)]
    for r, a in pairs:
        if r.get("claim") != a.get("claim") or r.get("seat") != a.get("seat"):
            print("✗ _id 对齐后 claim/seat 对不上，产物可能来自不同轮次，拒绝封存",
                  file=sys.stderr)
            return 1

    # 被审对象：原件优先（index.json 的 source 或 --artifact-root，按原仓库
    # 路径取原字节）；原件不可达时才退回 whole 整块重组，且任一文件不是
    # 单块 whole 就明确拒绝（普通多块文件的块字节 != 源字节，不许猜）。
    artifact_dir = out / "artifact"
    artifact_files: list[Path] = []
    root_arg = Path(args.artifact_root).resolve() if args.artifact_root else None
    src_root = Path(index.get("source", "")) if index.get("source") else None
    origin_root = root_arg or (src_root if src_root and src_root.is_dir() else None)
    if origin_root is not None:
        artifact_route = f"original-bytes: {origin_root}"
        for finfo in index["files"]:
            rel = finfo["file"]
            origin = origin_root / rel
            if not origin.is_file():
                print(f"✗ 原件缺失: {origin}", file=sys.stderr)
                return 1
            dest = artifact_dir / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(origin.read_bytes())
            artifact_files.append(dest)
    else:
        artifact_route = "whole-chunk-reconstruction（原件不可达，未与原仓核对）"
        for finfo in index["files"]:
            rel = finfo["file"]
            chunk_dir = src / finfo["chunk_dir"]
            man = json.loads((chunk_dir / "manifest.json").read_text(encoding="utf-8"))
            chunks = man.get("chunks") or []
            if len(chunks) != 1 or chunks[0].get("symbol") != "whole":
                print(f"✗ {rel} 不是整文件单块，且原件不可达（index.source 不在本机），"
                      "超出封存支持范围，拒绝封存", file=sys.stderr)
                return 1
            data = (chunk_dir / chunks[0]["file"]).read_bytes()
            dest = artifact_dir / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
            artifact_files.append(dest)
    print(f"[1/6] 被审对象已备齐: {len(artifact_files)} 个文件（{artifact_route}）")

    # 法院原始产物与分块整份留档
    shutil.copytree(src, out / "original", dirs_exist_ok=True)
    if (src / "chunks").is_dir():
        shutil.copytree(src / "chunks", out / "chunks", dirs_exist_ok=True)
    if (src / "verdict.md").is_file():
        shutil.copyfile(src / "verdict.md", out / "verdict.md")

    # 席位与模型：以 seat_log 首次出现序为准，模型取该席裁定行
    seats: list[str] = []
    for s in seat_log:
        if s["seat"] not in seats:
            seats.append(s["seat"])
    seat_model = {}
    for _, a in pairs:
        seat_model.setdefault(a["seat"], a.get("model") or "unknown")
    dims = sorted({SEAT_DIMENSION[s] for s in seats})
    repo_name = Path(index.get("source", "case")).name
    case_id = args.case_id or ("case-court-" + "".join(
        c if c.isalnum() else "-" for c in repo_name.lower()).strip("-"))

    key = ed25519.Ed25519PrivateKey.generate()
    brain = ReviewBrain(out, signing_key=key)
    brain.create_case(
        case_id,
        {"artifact_id": repo_name, "kind": "code",
         "snapshot_hash": "sha256:" + "00" * 32, "uri": "artifact/"},
        dims, rigor="standard", min_findings={d: 0 for d in dims},
        manifest_files=artifact_files, manifest_root=artifact_dir,
    )
    for s in seats:
        brain.grant_seat(SEAT_LEDGER_ID[s], "reviewer",
                         {"vendor": vendor_of(seat_model.get(s, "")),
                          "model": seat_model.get(s, "unknown"),
                          "host_id": "local", "thread_id": "court-run"},
                         [SEAT_DIMENSION[s]])
    print(f"[2/6] 立案 {case_id}，维度 {dims}，席位 {seats}")

    # 指控入账：quote 证据取被审文件原行（V11 锚点核对），法院证据说明作 ref
    file_lines: dict[str, list[str]] = {}
    for f in artifact_files:
        rel = f.relative_to(artifact_dir).as_posix()
        file_lines[rel] = f.read_text(encoding="utf-8", errors="replace").splitlines()

    def anchored_quote(rel: str, start: int, end: int) -> tuple[str, int]:
        lines = file_lines[rel]
        for ln in range(start, end + 1):
            if 1 <= ln <= len(lines) and lines[ln - 1].strip():
                return lines[ln - 1].strip(), ln
        return lines[start - 1].strip() if 1 <= start <= len(lines) else "", start

    fid_of: list[str] = []
    no_anchor_raw: list[int] = []  # 行号落空行/越界、无 quote 锚的原始序号（_id）
    for r, _a in pairs:
        rel = r["file"]
        start = int(r.get("line") or str(r.get("lines", "1")).split("-")[0])
        end = int(str(r.get("lines", str(start))).split("-")[-1])
        quote, qline = anchored_quote(rel, start, end)
        evidence = [{"kind": "ref", "content": str(r.get("evidence", ""))}]
        if quote:
            evidence.insert(0, {"kind": "quote", "content": quote,
                                "uri": f"{rel}:{qline}"})
        else:
            no_anchor_raw.append(len(fid_of) + 1)
        ev = brain.post_finding(
            seat_id=SEAT_LEDGER_ID[r["seat"]], dimension=SEAT_DIMENSION[r["seat"]],
            severity=r["severity"], claim=r["claim"], evidence=evidence,
            locator=f"{rel}:{r.get('lines', start)}", quote=quote,
        )
        fid_of.append(ev["payload"]["finding_id"])
    print(f"[3/6] 指控入账 {len(fid_of)} 条")

    # 每席必须 SCAN_DONE 才进质证阶段。法院留了覆盖说明的席用原文；
    # 没留的按 seat_log 的完成事实转录一条（出指控数以 findings 实数为准）。
    cov_by_seat = {c["seat"]: c.get("coverage", "") for c in coverage if c.get("seat")}
    kept_by_seat: dict[str, int] = {}
    for r, _a in pairs:
        kept_by_seat[r["seat"]] = kept_by_seat.get(r["seat"], 0) + 1
    n_files = len(index["files"])
    for s in seats:
        item = cov_by_seat.get(s) or (
            f"本席审完全部 {n_files} 个文件，出指控 {kept_by_seat.get(s, 0)} 条"
            "（据 seat_log 调用完成记录与 findings 转录）")
        brain.scan_done(SEAT_LEDGER_ID[s], SEAT_DIMENSION[s], [{"item": item, "result": "pass"}])

    # 裁定映射（法院口径）：merge 的 final_severity 是占位 INFO，不是降级；
    # 账本无 merged 状态，按「不改 core」接法记 overruled 并注明并入目标。
    # 只有 sustain 计入维持，且严重度取 final_severity or severity。
    sustained_sev: list[str] = []
    n_merge = 0
    for fid, (_r, a) in zip(fid_of, pairs):
        ruling_raw, final = a.get("ruling"), a.get("final_severity")
        if ruling_raw == "merge":
            into = a.get("into")
            target = f"F-{into:03d}" if isinstance(into, int) else f"#{into}"
            brain.verdict(fid, "overruled",
                          f"重复，合并至 {target}（原案 _id #{into}）：{a.get('reason', '')}")
            n_merge += 1
        elif ruling_raw == "overrule":
            brain.verdict(fid, "overruled", a.get("reason", ""))
        elif ruling_raw == "sustain" and final and final != a.get("severity"):
            brain.verdict(fid, "reclassified", a.get("reason", ""), severity_final=final)
            sustained_sev.append(final)
        elif ruling_raw == "sustain":
            brain.verdict(fid, "sustained", a.get("reason", ""))
            sustained_sev.append(final or a.get("severity"))
        else:
            print(f"✗ 未知 ruling {ruling_raw!r}，拒绝封存", file=sys.stderr)
            return 1
    print(f"[4/6] 裁定入账 {len(fid_of)} 条（维持 {len(sustained_sev)}，合并 {n_merge}）")

    release = ("reject" if any(s in ("BLOCKER", "MAJOR") for s in sustained_sev)
               else "conditional" if sustained_sev else "pass")
    brain.freeze(release)
    state = replay(brain.events())
    print(f"[5/6] 已冻结（{release}）：{len(brain.events())} 事件 / "
          f"{len(state['findings'])} findings")

    vr = subprocess.run([sys.executable, str(verifier / "verify_review_brain.py"), str(out)],
                        capture_output=True, text=True, encoding="utf-8", errors="replace")
    (out / "verifier.stdout.log").write_text(vr.stdout or "", encoding="utf-8")
    (out / "verifier.stderr.log").write_text(vr.stderr or "", encoding="utf-8")
    print((vr.stdout or vr.stderr).rstrip())

    verdict_out = out / "裁决书.md"
    rr = subprocess.run([sys.executable, str(core / "render_verdict.py"), str(out),
                         "-o", str(verdict_out)],
                        capture_output=True, text=True, encoding="utf-8", errors="replace")
    if rr.returncode != 0:
        print(f"⚠ 裁决书渲染失败 rc={rr.returncode}: {(rr.stderr or '')[-300:]}", file=sys.stderr)

    summary = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "kind": "court-case-sealed",
        "case_id": case_id,
        "source_case_dir": str(src),
        "source_repo": index.get("source"),
        "provenance": "法院开庭产物（findings/adjudicated/seat_log/coverage/verdict）"
                      "于封存时逐条转录入账；事件时间为封存时间，非开庭时间。",
        "dimension_mapping": SEAT_DIMENSION,
        "seat_id_mapping": SEAT_LEDGER_ID,
        "artifact_route": artifact_route,
        "rulings": {"sustained": len(sustained_sev), "merged": n_merge,
                    "total": len(fid_of)},
        "no_quote_anchor": {
            "count": len(no_anchor_raw),
            "raw_ids": no_anchor_raw,
            "note": "行号落空行或越界，只能以 ref 证据入账，V11 不核锚点，锚较弱",
        },
        "release_rule": "维持 BLOCKER/MAJOR 任一 → reject；仅 MINOR/INFO → conditional；无维持 → pass",
        "release": release,
        "ledger": {"events": len(brain.events()), "findings": len(state["findings"]),
                   "signed": True, "ephemeral_key": True},
        "verify": {"returncode": vr.returncode, "output": (vr.stdout or vr.stderr).strip()},
        "rendered_verdict": verdict_out.name if verdict_out.is_file() else None,
    }
    (out / "run_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[6/6] run_summary.json 已写，验证退出码 {vr.returncode}")
    return 0 if vr.returncode == 0 else 1


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    sys.exit(main())
