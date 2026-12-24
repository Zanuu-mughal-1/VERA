"""Extract editable job text without persisting the upload or invoking AI."""

import io
import zipfile

import pymupdf
from docx import Document


MAX_JOB_BYTES = 5 * 1024 * 1024


def read_job_document(data: bytes, suffix: str) -> str:
    if not data or len(data) > MAX_JOB_BYTES:
        raise ValueError("Choose a non-empty job document up to 5 MB.")
    try:
        if suffix in {".txt", ".md"}:
            text = data.decode("utf-8-sig")
        elif suffix == ".pdf" and data.lstrip().startswith(b"%PDF-"):
            with pymupdf.open(stream=data, filetype="pdf") as pdf:
                if pdf.needs_pass or len(pdf) > 30:
                    raise ValueError
                text = "\n".join(page.get_text() for page in pdf)
        elif suffix == ".docx":
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                if sum(i.file_size for i in archive.infolist()) > 20 * 1024 * 1024:
                    raise ValueError
            doc = Document(io.BytesIO(data))
            parts = [p.text for p in doc.paragraphs]
            parts.extend(cell.text for table in doc.tables for row in table.rows for cell in row.cells)
            text = "\n".join(parts)
        else:
            raise ValueError
    except Exception as exc:
        raise ValueError("Use an unlocked PDF (up to 30 pages), DOCX, or UTF-8 text file.") from exc
    if not text.strip() or "\x00" in text:
        raise ValueError("No readable text found. Paste the job description instead.")
    if len(text) > 50000:
        raise ValueError("Shorten the job description to 50,000 characters.")
    return text.strip()
