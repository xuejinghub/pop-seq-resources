"""Fallback for openly licensed article PDFs when archive JATS is unavailable."""

import hashlib
import re
import subprocess
from .extract import ACCESSION, observation, open_license
from .store import key, link


def extract_pdf(db, pid, data, url, license):
    with db.reconcile("observations", pid, url), db.reconcile("links", pid, url):
        _extract_pdf(db, pid, data, url, license)


def _extract_pdf(db, pid, data, url, license):
    lic = open_license(license)
    if not lic or not data.startswith(b"%PDF-"):
        raise ValueError("Licensed PDF required")
    # No publisher text is retained; locate only short structured factual values.
    result = subprocess.run(
        ["pdftotext", "-f", "1", "-l", "200", "-layout", "-", "-"],
        input=data,
        capture_output=True,
        timeout=45,
        check=True,
    )
    if not result.stdout.strip():
        raise ValueError("No extractable PDF text")
    db.put(
        "documents",
        id=key(pid, url),
        paper=pid,
        source=url,
        kind="PDF full text",
        license=lic,
        sha256=hashlib.sha256(data).hexdigest(),
    )
    for page, s in enumerate(
        result.stdout.decode("utf-8", errors="replace").split("\f"), 1
    ):
        section = re.split(r"(?im)^\s*(references|bibliography)\s*$", s, maxsplit=1)
        content = section[0]
        for acc in set(ACCESSION.findall(content)):
            link(
                db, pid, acc.upper(), "mentioned in full text", url, f"PDF page {page}"
            )
        for m in re.finditer(
            r"\b(\d[\d,]{0,8})\s+(individuals|offspring|trios|families|samples|breeds)\b",
            content,
            re.I,
        ):
            observation(
                db,
                pid,
                "cohort mention",
                "reported " + m[2].lower(),
                m[1],
                url,
                f"PDF page {page}",
                lic,
            )
        if len(section) > 1:
            break
    db.put("papers", id=pid, license=lic, fulltext="open PDF processed")
