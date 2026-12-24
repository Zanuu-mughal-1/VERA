"""Job import and the public entry points for authenticated evaluation."""

import io

import pymupdf
import pytest
from docx import Document

from app.services.job_document import MAX_JOB_BYTES, read_job_document


def test_cv_evaluator_entry_points(client):
    for path in ("evaluate.html", "evaluate.js", "styles/evaluate.css"):
        assert client.get("/web/" + path).status_code == 200
    assert b"evaluate.html" in client.get("/web/workspace/live.js").data
    assert b"'evaluate','CV Evaluator'" in client.get("/web/navigation.js").data
    assert client.post("/api/v1/job-document").status_code in (401, 503)


def test_document_text_and_tables():
    doc = Document()
    doc.add_paragraph("Data engineer")
    doc.add_table(rows=1, cols=1).cell(0, 0).text = "SQL"
    out = io.BytesIO()
    doc.save(out)
    assert read_job_document(out.getvalue(), ".docx") == "Data engineer\nSQL"
    with pymupdf.open() as pdf:
        pdf.new_page().insert_text((72, 72), "Software engineer")
        pdf.new_page().insert_text((72, 72), "Python")
        assert read_job_document(pdf.tobytes(), ".pdf").split() == ["Software", "engineer", "Python"]
    assert read_job_document(b"\xef\xbb\xbfDesigner", ".txt") == "Designer"
    assert read_job_document(b"# Designer", ".md") == "# Designer"


@pytest.mark.parametrize("suffix,data", [
    (".docx", b"broken"), (".pdf", b"wrong"), (".txt", b" "),
    (".exe", b"test"), (".txt", b"a" * 50001), (".txt", b"x" * (MAX_JOB_BYTES + 1)),
], ids=["docx", "pdf", "blank", "unsupported", "too-long", "too-large"])
def test_bad_job_documents(suffix, data):
    with pytest.raises(ValueError):
        read_job_document(data, suffix)
