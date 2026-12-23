"""Turn a pipeline RunResult into a plain, JSON-friendly dictionary.

Used by BOTH:
  * scripts/capture_baseline.py  - to write the snapshot file, and
  * tests/test_baseline_regression.py - to build the "current" picture that is
    compared against that snapshot.

Sharing one function guarantees the snapshot and the tests describe results in
exactly the same shape.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any, Dict, List, Union

PathLike = Union[str, Path]

def sha256_of(path: PathLike) -> str:
    """Fingerprint a file consistently across platforms."""
    file_path = Path(path)

    if file_path.suffix.lower() == ".md":
        content = file_path.read_text(encoding="utf-8")
        return hashlib.sha256(content.encode("utf-8")).hexdigest()

    digest = hashlib.sha256()
    with open(file_path, "rb") as handle:
        for block in iter(lambda: handle.read(65536), b""):
            digest.update(block)
    return digest.hexdigest()

def _requirement(req) -> Dict[str, Any]:
    return {
        "id": req.id,
        "skill": req.skill,
        "kind": req.kind.value,
        "weight": req.weight,
    }


def summarise_run(outcome, jd_path: PathLike, resume_paths: List[PathLike]) -> Dict[str, Any]:
    """Describe a finished run. `resume_paths` must be the same list, in the same
    order, that was passed to run(): candidate ids (CAND-001...) are assigned by
    position, so that order is how we map ids back to file names."""
    job = outcome.job

    ranking = []
    for position, result in enumerate(outcome.ranked, start=1):
        report = result.report
        index = int(report.candidate_id.split("-")[1]) - 1
        verdict = result.verdict
        profile = result.profile
        ranking.append(
            {
                "rank": position,
                "candidate_id": report.candidate_id,
                "file": Path(resume_paths[index]).name,
                "display_name": result.display_name,
                "score": report.score,
                "breakdown": report.breakdown.model_dump(),
                "experience_years": (
                    profile.total_experience_years if profile is not None else None
                ),
                "verdict_label": verdict.label if verdict else None,
                "must_have_hit": verdict.must_have_hit if verdict else None,
                "must_have_total": verdict.must_have_total if verdict else None,
                "flag_kinds": sorted(f.kind for f in report.flags),
                "requirements": {
                    m.requirement_id: m.strength.value
                    for m in sorted(report.matches, key=lambda m: m.requirement_id)
                },
            }
        )

    return {
        "inputs": {
            "jd": {"file": Path(jd_path).name, "sha256": sha256_of(jd_path)},
            "resumes": [
                {
                    "candidate_id": f"CAND-{i + 1:03d}",
                    "file": Path(p).name,
                    "sha256": sha256_of(p),
                }
                for i, p in enumerate(resume_paths)
            ],
        },
        "job": {
            "role_title": job.role_title,
            "minimum_experience_years": job.minimum_experience_years,
            "must_haves": [_requirement(r) for r in job.must_haves],
            "nice_to_haves": [_requirement(r) for r in job.nice_to_haves],
        },
        "ranking": ranking,
        "failed": [{"name": f.display_name, "error": f.error} for f in outcome.failed],
        "run_errors": list(outcome.errors),
    }
