"""N03 on real files: each upload limit at its exact size and one byte above, through the running stack.

Phase `sizes` (run with the worker stopped, so an accepted file is never read or sent to transcription):
for a 25 MiB PDF, a 200 MiB WAV and a 1 GiB MP4 it asks to upload, sends the bytes and completes;
the same file one byte larger is asked for honestly (declared size) and dishonestly (declares the limit,
sends one byte more). Each course is deleted at the end, which also deletes its queued job.

Phase `pages` (run with the worker started): a 151-page PDF and a 151-slide PPTX go all the way to the
worker, which must refuse them before reading. Files at 150 are checked with the worker's own
`preflight_limits` inside the backend container (`check_preflight.py`), so they cost no model call.

Usage:
  python run_input_limits.py make --dir DIR --video-seed SMALL.mp4
  python run_input_limits.py sizes|pages --dir DIR --base https://localhost:8443/api \
      --email EMAIL --password-file FILE --out results-PHASE.json
"""

import argparse
import json
import os
import random
import struct
import sys
import time

MIB = 1024 * 1024
LIMITS = {"pdf": 25 * MIB, "wav": 200 * MIB, "mp4": 1024 * MIB}


def _pdf(path, pages, size=None):
    import pymupdf

    def build(pad):
        doc = pymupdf.open()
        for n in range(pages):
            doc.new_page().insert_text((72, 72), f"Trang {n + 1} / {pages}: kiểm giới hạn tải lên.")
        if pad:
            doc.embfile_add("padding.bin", random.Random(pad).randbytes(pad))
        doc.save(path, deflate=False)
        doc.close()
        return os.path.getsize(path)

    if size is None:
        build(0)
        return
    pad = size - build(0) - 1024
    for _ in range(20):
        got = build(pad)
        if got == size:
            return
        if 0 < size - got < 512:
            # Whitespace after %%EOF is allowed and keeps the page count.
            with open(path, "ab") as f:
                f.write(b"\n" * (size - got))
            return
        pad += size - got
    raise SystemExit(f"could not make {path} exactly {size} bytes")


def _pptx(path, slides):
    from pptx import Presentation

    deck = Presentation()
    for n in range(slides):
        slide = deck.slides.add_slide(deck.slide_layouts[5])
        slide.shapes.title.text = f"Slide {n + 1} / {slides}"
    deck.save(path)


def _wav(path, size):
    # 48 kHz stereo 16-bit silence: 200 MiB is about 18 minutes, inside the 90-minute limit.
    data = size - 44
    assert data % 4 == 0
    with open(path, "wb") as f:
        f.write(b"RIFF" + struct.pack("<I", size - 8) + b"WAVEfmt " + struct.pack("<IHHIIHH", 16, 1, 2, 48000, 192000, 4, 16))
        f.write(b"data" + struct.pack("<I", data))
        f.truncate(size)


def _mp4(path, seed, size):
    # A short real MP4 followed by a top-level `free` box: ISO BMFF readers skip it by design.
    with open(seed, "rb") as src, open(path, "wb") as dst:
        dst.write(src.read())
        pad = size - dst.tell()
        assert pad >= 8
        dst.write(struct.pack(">I", pad) + b"free")
        dst.truncate(size)


def make(args):
    d = args.dir
    _pdf(f"{d}/limit.pdf", 150, LIMITS["pdf"])
    _pdf(f"{d}/pages-151.pdf", 151)
    _pptx(f"{d}/slides-150.pptx", 150)
    _pptx(f"{d}/slides-151.pptx", 151)
    _wav(f"{d}/limit.wav", LIMITS["wav"])
    _mp4(f"{d}/limit.mp4", args.video_seed, LIMITS["mp4"])
    for name in sorted(os.listdir(d)):
        print(name, os.path.getsize(f"{d}/{name}"))


class Api:
    def __init__(self, base, email, password):
        import httpx

        self.http = httpx.Client(base_url=base, verify=False, timeout=600)
        r = self.http.post("/auth/login", json={"email": email, "password": password})
        r.raise_for_status()
        self.http.headers["Authorization"] = f"Bearer {r.json()['access_token']}"

    def course(self, name):
        r = self.http.post("/courses", json={"name": name})
        r.raise_for_status()
        return r.json()["id"]

    def delete_course(self, course_id):
        return self.http.delete(f"/courses/{course_id}").status_code

    def ask(self, course_id, filename, size):
        body = {"filename": filename, "size": size, "allow_external_transcription": filename.endswith((".wav", ".mp4"))}
        return self.http.post("/documents/uploads", params={"course_id": course_id}, json=body)

    def put(self, document_id, path, extra=0):
        def chunks():
            with open(path, "rb") as f:
                while block := f.read(8 * MIB):
                    yield block
            if extra:
                yield b"\0" * extra

        started = time.monotonic()
        r = self.http.put(f"/documents/{document_id}/content", content=chunks(),
                          headers={"Content-Type": "application/octet-stream"})
        return r, round(time.monotonic() - started, 1)


def _row(case, response, **extra):
    detail = None
    try:
        detail = response.json().get("detail")
    except ValueError:
        pass
    return {"case": case, "status": response.status_code, "detail": detail, **extra}


def sizes(api, d):
    rows = []
    for ext, filename in (("pdf", "limit.pdf"), ("wav", "limit.wav"), ("mp4", "limit.mp4")):
        path, limit = f"{d}/{filename}", LIMITS[ext]
        course = api.course(f"N03 {ext}")
        try:
            asked = api.ask(course, filename, limit)
            rows.append(_row(f"{ext} at the limit: ask", asked, bytes=limit))
            doc = asked.json()["document_id"]
            put, seconds = api.put(doc, path)
            rows.append(_row(f"{ext} at the limit: send", put, bytes=limit, seconds=seconds))
            rows.append(_row(f"{ext} at the limit: complete", api.http.post(f"/documents/{doc}/complete")))
        finally:
            rows.append({"case": f"{ext}: delete course", "status": api.delete_course(course)})

        course = api.course(f"N03 {ext} over")
        try:
            rows.append(_row(f"{ext} one byte over, declared", api.ask(course, filename, limit + 1), bytes=limit + 1))
            # Declares the limit but sends one byte more: the streamed size is what counts.
            asked = api.ask(course, filename, limit)
            put, seconds = api.put(asked.json()["document_id"], path, extra=1)
            rows.append(_row(f"{ext} one byte over, declared at the limit: send", put, bytes=limit + 1, seconds=seconds))
        finally:
            rows.append({"case": f"{ext} over: delete course", "status": api.delete_course(course)})
    return rows


def pages(api, d):
    rows = []
    for filename in ("pages-151.pdf", "slides-151.pptx"):
        path = f"{d}/{filename}"
        course = api.course(f"N03 {filename}")
        try:
            asked = api.ask(course, filename, os.path.getsize(path))
            doc = asked.json()["document_id"]
            api.put(doc, path)
            done = api.http.post(f"/documents/{doc}/complete")
            rows.append(_row(f"{filename}: complete", done))
            job = done.json()["job_id"]
            status = {}
            for _ in range(120):
                status = api.http.get(f"/documents/jobs/{job}").json()
                if status.get("document_status") in ("failed", "chunked", "embedded"):
                    break
                time.sleep(2)
            rows.append({"case": f"{filename}: worker result", "status": status.get("document_status"),
                         "attempts": status.get("attempts"), "detail": status.get("last_error")})
        finally:
            rows.append({"case": f"{filename}: delete course", "status": api.delete_course(course)})
    return rows


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("phase", choices=["make", "sizes", "pages"])
    parser.add_argument("--dir", required=True)
    parser.add_argument("--video-seed")
    parser.add_argument("--base", default="https://localhost:8443/api")
    parser.add_argument("--email")
    parser.add_argument("--password-file")
    parser.add_argument("--out")
    args = parser.parse_args()
    if args.phase == "make":
        return make(args)
    import warnings

    warnings.filterwarnings("ignore")
    with open(args.password_file) as f:
        api = Api(args.base, args.email, f.read().strip())
    rows = (sizes if args.phase == "sizes" else pages)(api, args.dir)
    for row in rows:
        print(json.dumps(row, ensure_ascii=False))
    if args.out:
        with open(args.out, "w") as f:
            json.dump(rows, f, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    sys.exit(main())
