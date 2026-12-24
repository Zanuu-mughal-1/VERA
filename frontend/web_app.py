"""VERA (Verified Evidence Resume Analyzer) — HTML/CSS web frontend server.

Run:
    py frontend/web_app.py
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import uuid
from collections import OrderedDict
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List
from urllib.parse import urlsplit

from flask import Flask, Response, jsonify, redirect, request, send_from_directory
from werkzeug.utils import secure_filename

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.api.v1 import v1_bp  # noqa: E402
from app.api.dashboard import dashboard_bp  # noqa: E402
from app.api.recruiting import work as recruiting_api, public as recruiting_public
from app.llm.availability import resolve_evaluation
from app.auth import register_auth_blueprint  # noqa: E402
from app.config import get_settings, scoped_settings  # noqa: E402
from app.pipeline import CandidateResult, RunResult, run  # noqa: E402
from app.reporting.export import (  # noqa: E402
    RANKING_COLUMNS,
    REQUIREMENT_COLUMNS,
    build_ranking_rows,
    build_requirement_rows,
    to_csv,
    to_excel,
)
from app.schemas.evidence import EvidenceStrength  # noqa: E402

FRONTEND_DIR = Path(__file__).resolve().parent
UPLOAD_ROOT = Path(tempfile.gettempdir()) / "vera-resume-web-uploads"
UPLOAD_ROOT.mkdir(parents=True, exist_ok=True)

STRENGTH_META: Dict[EvidenceStrength, Dict[str, str]] = {
    EvidenceStrength.STRONG_PRODUCTION_EVIDENCE: {
        "symbol": "●",
        "tone": "strong",
        "label": "Shipped in production",
    },
    EvidenceStrength.PROFESSIONAL_EVIDENCE: {
        "symbol": "●",
        "tone": "pro",
        "label": "Used professionally",
    },
    EvidenceStrength.PROJECT_EVIDENCE: {
        "symbol": "◐",
        "tone": "project",
        "label": "Project work",
    },
    EvidenceStrength.MENTIONED: {
        "symbol": "○",
        "tone": "mentioned",
        "label": "Listed only, no described work",
    },
    EvidenceStrength.NOT_FOUND: {
        "symbol": "·",
        "tone": "missing",
        "label": "No evidence found",
    },
}

app = Flask(
    __name__,
    template_folder=str(FRONTEND_DIR / "templates"),
    static_folder=str(FRONTEND_DIR / "static"),
)
app.config["MAX_CONTENT_LENGTH"] = 50 * 1024 * 1024  # 50 MB total batch limit

# Keep a bounded in-memory cache of recent runs for instant Excel/CSV/JSON downloads.
_RUN_CACHE: "OrderedDict[str, RunResult]" = OrderedDict()
_MAX_CACHED_RUNS = 12

register_auth_blueprint(app)
app.register_blueprint(v1_bp)
app.register_blueprint(dashboard_bp)
app.register_blueprint(recruiting_api)
app.register_blueprint(recruiting_public)


def _cache_run(outcome: RunResult) -> str:
    run_id = uuid.uuid4().hex[:12]
    _RUN_CACHE[run_id] = outcome
    while len(_RUN_CACHE) > _MAX_CACHED_RUNS:
        _RUN_CACHE.popitem(last=False)
    return run_id


def _save_upload(file_storage, session_dir: Path) -> Path:
    filename = secure_filename(file_storage.filename or "document.pdf") or "document.pdf"
    target = session_dir / filename
    if target.exists():
        stem, suffix = target.stem, target.suffix
        target = session_dir / f"{stem}_{uuid.uuid4().hex[:6]}{suffix}"
    file_storage.save(str(target))
    return target


def _serialize_candidate(result: CandidateResult, rank_pos: int) -> Dict[str, Any]:
    report = result.report
    v = result.verdict
    return {
        "rank": rank_pos,
        "candidate_id": report.candidate_id,
        "display_name": result.display_name,
        "score": round(report.score, 1),
        "verdict": (
            {
                "label": v.label,
                "tone": v.tone,
                "headline": v.headline,
                "strengths": v.strengths,
                "thin": v.thin,
                "gaps": v.gaps,
                "questions": v.questions,
                "must_have_hit": v.must_have_hit,
                "must_have_total": v.must_have_total,
            }
            if v
            else None
        ),
        "breakdown": [
            {"label": label, "value": round(float(val), 1)}
            for label, val in report.breakdown.as_rows()
        ],
        "experience_years": (
            round(result.profile.total_experience_years, 1)
            if result.profile and result.profile.total_experience_years is not None
            else None
        ),
        "links": result.links(),
        "enrichment_notes": result.enrichment_notes(),
        "flags": [
            {"kind": f.kind, "detail": f.detail, "requirement_id": f.requirement_id}
            for f in report.flags[:8]
        ],
        "matches": {
            m.requirement_id: {
                "requirement_id": m.requirement_id,
                "skill": m.skill,
                "strength": m.strength.value,
                "meta": STRENGTH_META[m.strength],
                "evidence": [
                    {
                        "source": ev.source.value,
                        "quote": ev.quote,
                        "context": ev.context,
                        "verified": ev.verified,
                    }
                    for ev in m.evidence[:2]
                ],
            }
            for m in report.matches
        },
    }


def _serialize_outcome(outcome: RunResult, run_id: str, top_n: int) -> Dict[str, Any]:
    job = outcome.job
    ranked = outcome.ranked
    req_rows = build_requirement_rows(job, ranked) if job and ranked else []
    return {
        "run_id": run_id,
        "total_reviewed": len(ranked),
        "top_n": top_n,
        "job": {
            "role_title": job.role_title,
            "minimum_experience_years": job.minimum_experience_years,
            "must_haves": [
                {"id": r.id, "skill": r.skill, "weight": r.weight, "kind": r.kind.value}
                for r in job.must_haves
            ],
            "nice_to_haves": [
                {"id": r.id, "skill": r.skill, "weight": r.weight, "kind": r.kind.value}
                for r in job.nice_to_haves
            ],
        },
        "candidates": [
            _serialize_candidate(r, i) for i, r in enumerate(ranked[:top_n], start=1)
        ],
        "failed": [
            {"name": f.display_name, "error": f.error} for f in outcome.failed
        ],
        "requirement_table": req_rows,
        "requirement_columns": REQUIREMENT_COLUMNS,
        "has_excel": bool(to_excel(job, ranked)) if job and ranked else False,
    }


@app.get("/web/")
@app.get("/web/<path:filename>")
def original_site(filename="index.html"):
    return send_from_directory(ROOT / "Frontend Web", filename)


@app.route("/")
def index():
    return redirect("/web/")


@app.before_request
def protect_standalone_analyzer():
    # The legacy analyzer stores results in a shared process cache. Keep its
    # offline regression harness separate from authenticated production data.
    if request.endpoint in {"api_sample_jd", "api_evaluate", "api_export"} and not app.testing:
        return jsonify(error="Use an approved job in your workspace for evaluations and exports."), 410


@app.get("/api/booking")
def booking():
    url = os.environ.get("VERA_BOOKING_URL", "").strip()
    try:
        parsed = urlsplit(url)
        if parsed.scheme == "https" and parsed.hostname and parsed.username is None:
            return jsonify(url=url)
    except ValueError:
        pass
    return jsonify(url=None)


@app.route("/api/config", methods=["GET"])
def api_config():
    if not app.testing:
        evaluation = resolve_evaluation(get_settings())
        return jsonify(provider=evaluation.provider, model=evaluation.model,
                       configured=evaluation.available, reason=evaluation.reason)
    provider = request.args.get("provider")
    model = request.args.get("model")
    with scoped_settings(provider=provider, model=model or None) as settings:
        return jsonify(
            {
                "provider": settings.provider,
                "model": settings.model_name(),
                "configured": settings.is_configured(),
                "has_openai_key": bool(settings.openai_api_key),
                "has_anthropic_key": bool(settings.anthropic_api_key),
            }
        )


@app.route("/api/sample-jd", methods=["GET"])
def api_sample_jd():
    sample = ROOT / "data" / "jd" / "senior_ai_engineer.md"
    if not sample.exists():
        return jsonify({"error": "Bundled sample JD not found."}), 404
    return jsonify({"text": sample.read_text(encoding="utf-8")})


@app.route("/api/evaluate", methods=["POST"])
def api_evaluate():
    provider = (request.form.get("provider") or "mock").strip().lower()
    model = (request.form.get("model") or "").strip() or None
    with scoped_settings(provider=provider, model=model):
        UPLOAD_ROOT.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=UPLOAD_ROOT) as directory:
            return _evaluate_with_settings(Path(directory))


def _evaluate_with_settings(session_dir: Path):
    settings = get_settings()
    provider = settings.provider
    enrich = request.form.get("enrich", "true").lower() in ("true", "1", "yes", "on")
    try:
        top_n = max(3, min(50, int(request.form.get("top_n", 10))))
    except ValueError:
        top_n = 10

    if not settings.is_configured():
        env_key = "OPENAI_API_KEY" if provider == "openai" else "ANTHROPIC_API_KEY"
        return (
            jsonify(
                {
                    "error": f"{env_key} is missing from .env. Add it or switch to the offline 'mock' provider."
                }
            ),
            400,
        )

    jd_text = (request.form.get("jd_text") or "").strip()
    jd_file = request.files.get("jd_file")
    use_sample_jd = request.form.get("use_sample_jd", "false").lower() in ("true", "1", "yes", "on")

    jd_source = None
    jd_is_text = False
    if len(jd_text) >= 40:
        jd_source = jd_text
        jd_is_text = True
    elif jd_file and jd_file.filename:
        jd_source = str(_save_upload(jd_file, session_dir))
    elif use_sample_jd:
        sample = ROOT / "data" / "jd" / "senior_ai_engineer.md"
        if sample.exists():
            jd_source = str(sample)

    if not jd_source:
        return (
            jsonify(
                {
                    "error": "Please provide a job description (at least 40 characters), upload a JD file, or select the bundled sample JD."
                }
            ),
            400,
        )

    resume_files = [f for f in request.files.getlist("resumes") if f and f.filename]
    use_sample_resumes = request.form.get("use_sample_resumes", "false").lower() in (
        "true",
        "1",
        "yes",
        "on",
    )

    resume_paths: List[str] = [str(_save_upload(f, session_dir)) for f in resume_files]
    if not resume_paths and use_sample_resumes:
        resume_paths = [str(p) for p in sorted((ROOT / "data" / "resumes").glob("*.pdf"))]

    if not resume_paths:
        return (
            jsonify(
                {
                    "error": "Please upload at least one resume (.pdf or .docx) or select the bundled sample resumes."
                }
            ),
            400,
        )

    try:
        outcome = run(jd_source, resume_paths, jd_is_text=jd_is_text, enrich=enrich)
    except Exception as exc:
        return jsonify({"error": f"Evaluation failed: {exc}"}), 500

    if not outcome.job:
        msg = outcome.errors[0] if outcome.errors else "Could not parse the job description."
        return jsonify({"error": msg}), 400

    if not outcome.ranked:
        return (
            jsonify(
                {
                    "error": "No resumes could be processed.",
                    "failed": [{"name": f.display_name, "error": f.error} for f in outcome.failed],
                }
            ),
            400,
        )

    run_id = _cache_run(outcome)
    return jsonify(_serialize_outcome(outcome, run_id, top_n))


@app.route("/api/export/<run_id>/<fmt>", methods=["GET"])
def api_export(run_id: str, fmt: str):
    outcome = _RUN_CACHE.get(run_id)
    if not outcome or not outcome.job or not outcome.ranked:
        return jsonify({"error": "Evaluation session expired. Please run the evaluation again."}), 404

    job = outcome.job
    ranked = outcome.ranked
    stamp = datetime.now().strftime("%Y%m%d_%H%M")
    safe_role = "".join(c if c.isalnum() or c in "-_" else "_" for c in job.role_title)[:40]
    base = f"evaluation_{safe_role}_{stamp}"

    if fmt == "xlsx":
        workbook = to_excel(job, ranked)
        if not workbook:
            return jsonify({"error": "Excel export requires openpyxl."}), 400
        return Response(
            workbook,
            mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f'attachment; filename="{base}.xlsx"'},
        )

    if fmt == "requirements_csv":
        data = to_csv(build_requirement_rows(job, ranked), REQUIREMENT_COLUMNS)
        return Response(
            data,
            mimetype="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{base}_requirements.csv"'},
        )

    if fmt == "ranking_csv":
        data = to_csv(build_ranking_rows(job, ranked), RANKING_COLUMNS)
        return Response(
            data,
            mimetype="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{base}_ranking.csv"'},
        )

    if fmt == "json":
        payload = {
            "role": job.role_title,
            "minimum_experience_years": job.minimum_experience_years,
            "candidates": [
                {
                    "rank": i,
                    "name": r.display_name,
                    "score": r.report.score,
                    "verdict": r.verdict.label if r.verdict else "",
                    "breakdown": r.report.breakdown.model_dump(),
                    "matches": [m.model_dump(mode="json") for m in r.report.matches],
                    "flags": [f.model_dump() for f in r.report.flags],
                }
                for i, r in enumerate(ranked, start=1)
            ],
        }
        return Response(
            json.dumps(payload, indent=2),
            mimetype="application/json; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{base}.json"'},
        )

    return jsonify({"error": "Unsupported export format."}), 400


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8501))
    app.run(host="0.0.0.0", port=port, debug=False)
