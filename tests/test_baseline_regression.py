"""B01 regression tests: evaluation pipeline, scoring and ranking.

These protect the behaviour captured in tests/baseline/baseline_snapshot.json
(created from the real code by scripts/capture_baseline.py). If a future change
alters a score, the ranking order, a breakdown value, a weight or the sample
data, one of these tests fails and tells you exactly what moved.

All tests are offline: mock provider, enrich=False, no API keys, no network.
Run only these (and the API ones) with:   python -m pytest -m b01 -q
"""

from __future__ import annotations

import hashlib

import pytest

from app.agents.jd_agent import analyze_jd
from app.config import get_settings
from app.pipeline import run
from app.schemas.evidence import (
    EvidenceItem,
    EvidenceSource,
    EvidenceStrength,
    RequirementMatch,
)
from app.scoring.score import STRENGTH_MULTIPLIER, score_candidate
from tests.baseline.summary import sha256_of, summarise_run

pytestmark = pytest.mark.b01

# Absolute tolerance for scores. Scores are rounded to 1 decimal place, so 0.05
# allows for float noise but still catches any real change.
SCORE_TOL = 0.05

# The ranking recorded by hand during the manual baseline check. It is kept here
# as an INDEPENDENT cross-check of the machine-generated snapshot: if the two
# ever disagree, someone must find out which one is wrong.
MANUAL_RECORD = [
    ("candidate_001.pdf", 76.2),
    ("candidate_002.pdf", 63.6),
    ("candidate_004.pdf", 51.8),
    ("candidate_005.pdf", 42.7),
    ("candidate_007.pdf", 36.3),
    ("candidate_003.pdf", 32.8),
    ("candidate_006.pdf", 30.1),
    ("candidate_008.pdf", 23.0),
]


@pytest.fixture(scope="module")
def jd_text(jd_path):
    return jd_path.read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def sample_job(jd_text):
    return analyze_jd(jd_text)


def _matches(job, strength):
    """One match per requirement, all at the same evidence strength."""
    return [
        RequirementMatch(requirement_id=r.id, skill=r.skill, strength=strength)
        for r in job.requirements
    ]


# ------------------------------------------------------- configuration

def test_runs_in_offline_mock_mode_without_keys():
    s = get_settings()
    assert s.provider == "mock"
    assert s.model_name() == "mock-heuristic"
    assert s.is_configured() is True
    assert s.openai_api_key == ""
    assert s.anthropic_api_key == ""


def test_scoring_weights_are_the_baseline_weights():
    s = get_settings()
    assert s.weight_must_have == 70.0
    assert s.weight_nice_to_have == 10.0
    assert s.weight_experience == 15.0
    assert s.weight_external == 5.0
    assert (
        s.weight_must_have + s.weight_nice_to_have + s.weight_experience + s.weight_external
    ) == 100.0


def test_evidence_strength_multipliers_are_unchanged():
    assert STRENGTH_MULTIPLIER == {
        EvidenceStrength.NOT_FOUND: 0.0,
        EvidenceStrength.MENTIONED: 0.25,
        EvidenceStrength.PROJECT_EVIDENCE: 0.60,
        EvidenceStrength.PROFESSIONAL_EVIDENCE: 0.85,
        EvidenceStrength.STRONG_PRODUCTION_EVIDENCE: 1.0,
    }


def test_snapshot_was_captured_with_the_same_configuration(snapshot):
    cfg = snapshot["config"]
    s = get_settings()
    assert cfg["provider"] == "mock"
    assert cfg["model"] == "mock-heuristic"
    assert cfg["enrich"] is False
    assert cfg["weights"] == {
        "must_have": s.weight_must_have,
        "nice_to_have": s.weight_nice_to_have,
        "experience": s.weight_experience,
        "external": s.weight_external,
    }


# ------------------------------------------------------- inputs

def test_sample_dataset_is_unchanged(snapshot, jd_path, resume_paths):
    assert [p.name for p in resume_paths] == [r["file"] for r in snapshot["inputs"]["resumes"]]
    assert sha256_of(jd_path) == snapshot["inputs"]["jd"]["sha256"], "sample JD changed"
    for path, recorded in zip(resume_paths, snapshot["inputs"]["resumes"]):
        if sha256_of(path) == recorded["sha256"]:
            continue
        # The Windows snapshot expanded LF to CRLF for these ReportLab fixtures.
        # Compare the exact historical bytes in memory. Rewriting the PDFs on
        # disk would invalidate their cross-reference offsets.
        raw = path.read_bytes()
        assert b"\r" not in raw, f"{path.name} has unexpected line endings"
        historical = raw.replace(b"\n", b"\r\n")
        assert hashlib.sha256(historical).hexdigest() == recorded["sha256"], f"{path.name} changed"


def test_sample_job_description_is_parsed(sample_run, snapshot):
    job = sample_run.job
    assert job is not None
    assert job.role_title == snapshot["job"]["role_title"] == "Senior AI Engineer"
    assert job.minimum_experience_years == snapshot["job"]["minimum_experience_years"] == 5.0


def test_job_requirements_and_weights_match_snapshot(sample_run, snapshot):
    job = sample_run.job
    assert [
        {"id": r.id, "skill": r.skill, "kind": r.kind.value, "weight": r.weight}
        for r in job.must_haves
    ] == snapshot["job"]["must_haves"]
    assert [
        {"id": r.id, "skill": r.skill, "kind": r.kind.value, "weight": r.weight}
        for r in job.nice_to_haves
    ] == snapshot["job"]["nice_to_haves"]


# ------------------------------------------------------- pipeline

def test_all_sample_resumes_are_processed(sample_run):
    assert len(sample_run.results) == 8
    assert sample_run.failed == []
    assert sample_run.errors == []
    assert len(sample_run.ranked) == 8


def test_enrichment_is_disabled_in_baseline_runs(sample_run):
    for result in sample_run.results:
        assert result.github is None, f"{result.display_name} ran GitHub enrichment"
        assert result.portfolio is None, f"{result.display_name} ran portfolio enrichment"
        assert "GitHub" not in result.enrichment_notes()
        assert "Portfolio" not in result.enrichment_notes()


def test_repeated_runs_with_fixed_inputs_are_identical(sample_run, jd_path, resume_paths):
    paths = [str(p) for p in resume_paths]
    first = summarise_run(sample_run, jd_path, paths)
    second = summarise_run(run(str(jd_path), paths, enrich=False), jd_path, paths)
    third = summarise_run(run(str(jd_path), paths, enrich=False), jd_path, paths)
    assert first == second == third


# ------------------------------------------------------- ranking and scores

def test_expected_candidates_are_present(sample_run, snapshot):
    live = {r.report.candidate_id for r in sample_run.ranked}
    expected = {row["candidate_id"] for row in snapshot["ranking"]}
    assert live == expected
    assert len(expected) == 8


def test_ranking_order_matches_snapshot(sample_run, snapshot, jd_path, resume_paths):
    live = summarise_run(sample_run, jd_path, [str(p) for p in resume_paths])["ranking"]
    assert [r["file"] for r in live] == [r["file"] for r in snapshot["ranking"]]
    assert [r["candidate_id"] for r in live] == [r["candidate_id"] for r in snapshot["ranking"]]


def test_scores_match_snapshot(sample_run, snapshot, jd_path, resume_paths):
    live = summarise_run(sample_run, jd_path, [str(p) for p in resume_paths])["ranking"]
    for now, base in zip(live, snapshot["ranking"]):
        assert now["score"] == pytest.approx(base["score"], abs=SCORE_TOL), (
            f"{base['file']} score moved: baseline {base['score']} -> now {now['score']}"
        )


def test_score_breakdowns_match_snapshot(sample_run, snapshot, jd_path, resume_paths):
    live = summarise_run(sample_run, jd_path, [str(p) for p in resume_paths])["ranking"]
    for now, base in zip(live, snapshot["ranking"]):
        for part, value in base["breakdown"].items():
            assert now["breakdown"][part] == pytest.approx(value, abs=SCORE_TOL), (
                f"{base['file']}: '{part}' moved from {value} to {now['breakdown'][part]}"
            )


def test_requirement_evidence_strengths_match_snapshot(sample_run, snapshot, jd_path, resume_paths):
    live = summarise_run(sample_run, jd_path, [str(p) for p in resume_paths])["ranking"]
    for now, base in zip(live, snapshot["ranking"]):
        assert now["requirements"] == base["requirements"], f"{base['file']} evidence changed"
        assert now["flag_kinds"] == base["flag_kinds"], f"{base['file']} validator flags changed"
        assert now["verdict_label"] == base["verdict_label"]
        assert now["experience_years"] == base["experience_years"]
        assert now["display_name"] == base["display_name"]


def test_snapshot_agrees_with_the_manual_record(snapshot):
    """Cross-check: machine-captured snapshot vs the table recorded by hand."""
    recorded = [(row["file"], row["score"]) for row in snapshot["ranking"]]
    assert [f for f, _ in recorded] == [f for f, _ in MANUAL_RECORD]
    for (file_name, score), (_, manual_score) in zip(recorded, MANUAL_RECORD):
        assert score == pytest.approx(manual_score, abs=SCORE_TOL), file_name


def test_scores_are_sorted_highest_first(sample_run):
    scores = [r.report.score for r in sample_run.ranked]
    assert scores == sorted(scores, reverse=True)


def test_score_equals_sum_of_breakdown_and_respects_weight_budgets(sample_run):
    s = get_settings()
    for r in sample_run.ranked:
        b = r.report.breakdown
        assert r.report.score == pytest.approx(round(b.total, 1), abs=SCORE_TOL)
        assert 0 <= b.must_have_coverage <= s.weight_must_have
        assert 0 <= b.nice_to_have_coverage <= s.weight_nice_to_have
        assert 0 <= b.experience_fit <= s.weight_experience
        assert 0 <= b.external_evidence <= s.weight_external


# --------------------------------------------- scoring rules, known inputs
# These do not need any PDF. Expected numbers are worked out by hand from the
# rules in app/scoring/score.py, so they pin the formula itself.

def test_precondition_sample_job_requires_five_years(sample_job):
    assert sample_job.minimum_experience_years == 5.0
    assert sample_job.must_haves


def test_best_possible_evidence_scores_95_without_external_sources(sample_job):
    score, b, _ = score_candidate(sample_job, _matches(sample_job, EvidenceStrength.STRONG_PRODUCTION_EVIDENCE), 10.0)
    assert (b.must_have_coverage, b.nice_to_have_coverage, b.experience_fit, b.external_evidence) == (
        pytest.approx(70.0, abs=SCORE_TOL), pytest.approx(10.0, abs=SCORE_TOL),
        pytest.approx(15.0, abs=SCORE_TOL), 0.0,
    )
    assert score == pytest.approx(95.0, abs=SCORE_TOL)


@pytest.mark.parametrize(
    "strength,multiplier",
    [
        (EvidenceStrength.NOT_FOUND, 0.0),
        (EvidenceStrength.MENTIONED, 0.25),
        (EvidenceStrength.PROJECT_EVIDENCE, 0.60),
        (EvidenceStrength.PROFESSIONAL_EVIDENCE, 0.85),
        (EvidenceStrength.STRONG_PRODUCTION_EVIDENCE, 1.0),
    ],
)
def test_must_have_points_scale_with_evidence_strength(sample_job, strength, multiplier):
    _, b, _ = score_candidate(sample_job, _matches(sample_job, strength), 10.0)
    assert b.must_have_coverage == pytest.approx(70.0 * multiplier, abs=SCORE_TOL)
    expected_nice = 10.0 * multiplier if sample_job.nice_to_haves else 10.0
    assert b.nice_to_have_coverage == pytest.approx(expected_nice, abs=SCORE_TOL)


@pytest.mark.parametrize(
    "years,expected_points",
    [
        (10.0, 15.0),   # meets the 5-year minimum
        (5.0, 15.0),    # exactly meets it
        (2.5, 7.5),     # half the required years -> half the points
        (1.0, 4.5),     # ratio 0.2 is floored at 30% of 15
        (None, 10.5),   # unknown experience -> 70% of 15
    ],
)
def test_experience_points_rule(sample_job, years, expected_points):
    _, b, _ = score_candidate(sample_job, _matches(sample_job, EvidenceStrength.MENTIONED), years)
    assert b.experience_fit == pytest.approx(expected_points, abs=SCORE_TOL)


@pytest.mark.parametrize(
    "sources,expected",
    [
        ([], 0.0),
        ([EvidenceSource.RESUME], 0.0),        # resume evidence is not "external"
        ([EvidenceSource.GITHUB], 2.5),
        ([EvidenceSource.GITHUB, EvidenceSource.PORTFOLIO], 5.0),
    ],
)
def test_external_evidence_points_rule(sample_job, sources, expected):
    matches = [
        RequirementMatch(
            requirement_id=r.id,
            skill=r.skill,
            strength=EvidenceStrength.MENTIONED,
            evidence=[EvidenceItem(source=src, quote="q", verified=True) for src in sources] if i == 0 else [],
        )
        for i, r in enumerate(sample_job.requirements)
    ]
    _, b, _ = score_candidate(sample_job, matches, 10.0)
    assert b.external_evidence == pytest.approx(expected, abs=SCORE_TOL)


def test_unverified_external_evidence_earns_nothing(sample_job):
    matches = [
        RequirementMatch(
            requirement_id=r.id,
            skill=r.skill,
            strength=EvidenceStrength.MENTIONED,
            evidence=[EvidenceItem(source=EvidenceSource.GITHUB, quote="q", verified=False)] if i == 0 else [],
        )
        for i, r in enumerate(sample_job.requirements)
    ]
    _, b, _ = score_candidate(sample_job, matches, 10.0)
    assert b.external_evidence == 0.0
