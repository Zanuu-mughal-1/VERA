"""Investigate how the live ranking compares with data/synthetic/ground_truth.json.

Run from the project root:

    python scripts/compare_ground_truth.py

Purpose: the manual baseline notes said "Ground-truth exact matches: 4/8", but
that figure was not defined. This READ-ONLY script computes several clearly
defined metrics so we can see which one (if any) gives 4/8, and so the
baseline document quotes a number that can be reproduced.

It changes nothing and writes nothing.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

os.environ["LLM_PROVIDER"] = "mock"
for key in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GITHUB_TOKEN"):
    os.environ[key] = ""

from app.config import get_settings, override  # noqa: E402
from app.pipeline import run  # noqa: E402
from app.schemas.evidence import EvidenceStrength  # noqa: E402

JD_PATH = ROOT / "data" / "jd" / "senior_ai_engineer.md"
RESUME_DIR = ROOT / "data" / "resumes"
GT_PATH = ROOT / "data" / "synthetic" / "ground_truth.json"


def main() -> int:
    get_settings(refresh=True)
    override(provider="mock")
    resumes = sorted(RESUME_DIR.glob("*.pdf"))
    truth = json.loads(GT_PATH.read_text(encoding="utf-8"))
    outcome = run(str(JD_PATH), [str(p) for p in resumes], enrich=False)

    # CAND-00N is assigned by position in the sorted file list.
    stem_of = {f"CAND-{i + 1:03d}": p.stem for i, p in enumerate(resumes)}
    actual_order = [stem_of[r.report.candidate_id] for r in outcome.ranked]
    expected_order = truth["expected_rank_order"]
    n = len(expected_order)

    print("RANK ORDER")
    print(f"{'pos':<4}{'expected (ground truth)':<26}{'actual (live run)':<22}{'same?'}")
    for i in range(n):
        same = "yes" if expected_order[i] == actual_order[i] else "no"
        print(f"{i + 1:<4}{expected_order[i]:<26}{actual_order[i]:<22}{same}")

    exact = sum(1 for a, b in zip(expected_order, actual_order) if a == b)
    exp_pos = {c: i for i, c in enumerate(expected_order)}
    act_pos = {c: i for i, c in enumerate(actual_order)}
    within_one = sum(1 for c in expected_order if abs(exp_pos[c] - act_pos[c]) <= 1)
    d2 = sum((exp_pos[c] - act_pos[c]) ** 2 for c in expected_order)
    spearman = 1 - (6 * d2) / (n * (n * n - 1))
    top3 = len(set(expected_order[:3]) & set(actual_order[:3]))

    print("\nMETRIC A - rank order")
    print(f"  Exact same position:            {exact}/{n}")
    print(f"  Within one position:            {within_one}/{n}")
    print(f"  Top-3 overlap (as a set):       {top3}/3")
    print(f"  Spearman rank correlation:      {spearman:.3f}")

    # Metric B: does each requirement's evidence strength match the labels?
    job_ids = {r.id for r in outcome.job.requirements}
    total = agree = near = unknown = 0
    per_candidate = {}
    disagreements = []
    for r in outcome.ranked:
        stem = stem_of[r.report.candidate_id]
        labels = truth["candidates"][stem]["requirements"]
        actual = {m.requirement_id: m.strength for m in r.report.matches}
        c_total = c_agree = 0
        for req_id, label in labels.items():
            if req_id not in job_ids or req_id not in actual:
                unknown += 1
                continue
            want = EvidenceStrength(label)
            got = actual[req_id]
            total += 1
            c_total += 1
            if want == got:
                agree += 1
                c_agree += 1
            else:
                disagreements.append((stem, req_id, want.value, got.value))
            if abs(want.rank - got.rank) <= 1:
                near += 1
        per_candidate[stem] = (c_agree, c_total)

    print("\nMETRIC B - per-requirement evidence strength vs labels")
    print(f"  Exact strength agreement:       {agree}/{total}")
    print(f"  Within one strength level:      {near}/{total}")
    print(f"  Labelled ids not in this job:   {unknown}")
    print("  Per candidate (exact agreement):")
    for stem in expected_order:
        a, t = per_candidate.get(stem, (0, 0))
        print(f"    {stem}: {a}/{t}")

    print("\nMETRIC C - candidates whose requirements ALL match the labels")
    perfect = [s for s, (a, t) in per_candidate.items() if t and a == t]
    print(f"  {len(perfect)}/{n}: {', '.join(perfect) if perfect else 'none'}")

    print("\nDISAGREEMENTS (candidate, requirement, label says, live run says)")
    for row in disagreements:
        print("  %s  %s  expected=%s  actual=%s" % row)

    print("\nNOTE: ground_truth.json says its labels were judged from resume text only,")
    print("before GitHub/portfolio enrichment, which matches enrich=False here.")
    print("Look at the numbers above and tell us which metric reads 4/8 (if any).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
