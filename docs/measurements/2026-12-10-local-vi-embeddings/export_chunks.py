"""Cut the local course files with the app's own reader and chunker (no paid formula re-read), and map each
benchmark question to its gold chunk by the content hash benchmark_chunking stored (sha256 of the text and a NUL).
A question whose chunk reads differently now (formulas are not re-read here) has no gold and is left out."""
import hashlib, json, re, sys
from collections import Counter
from pathlib import Path

from app.ingestion.chunker import chunk_units, document_title
from app.ingestion.document_readers import read_document

docs, questions_path, out = map(Path, sys.argv[1:4])
SUBJECTS = ("advanced-programming", "calculus 1", "operating-system", "scientific-socialism")
chunks = []
for subject in SUBJECTS:
    for f in sorted(p for p in (docs / subject).iterdir() if p.is_file()):
        units = read_document(str(f), course_id=subject)
        for i, c in enumerate(chunk_units(units, title=document_title(f.name))):
            chunks.append({"course": subject, "file": f.name, "chunk_index": i, "content": c.content,
                           "sha": hashlib.sha256(c.content.encode() + b"\0").hexdigest()})
        print(subject, f.name, sum(1 for c in chunks if c["file"] == f.name), flush=True)
by_sha = {c["sha"]: n for n, c in enumerate(chunks)}
qs = json.loads(questions_path.read_text())
kept, exact = [], 0
for q in qs:
    if q["course"] not in SUBJECTS or not any(c["file"] == q["file"] for c in chunks):
        continue
    sha = q["chunk_moi"]["content_sha"]
    if sha in by_sha:
        kept.append({**q, "gold": by_sha[sha]}); exact += 1
    else:
        kept.append({**q, "gold": None})
json.dump({"chunks": chunks, "questions": kept}, out.open("w"), ensure_ascii=False)
print(f"chunks={len(chunks)} questions={len(kept)} exact={exact}")
