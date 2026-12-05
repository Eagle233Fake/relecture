"""The platform's slide snapshots for a class: kept on disk, duplicates dropped, bound into a PDF.

The platform photographs the projector every so often while a slide is up, so the same slide
often comes back as the very same image file several times. Images are compared by content
(md5), and only a slide's first appearance in the class is kept.
"""
from __future__ import annotations

import hashlib
import re
import shutil
import struct
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx

from . import config, db

SLIDES_DIR = config.DATA_DIR / "slides"
NAME = re.compile(r"^[0-9a-f]{16}$")


def _name(url: str) -> str:
    return hashlib.sha1(url.encode()).hexdigest()[:16]


def path(lesson_id: int, name: str) -> Path | None:
    if not NAME.match(name):
        return None
    p = SLIDES_DIR / str(lesson_id) / f"{name}.jpg"
    return p if p.is_file() else None


def _fetch(client: httpx.Client, url: str, dest: Path) -> None:
    if dest.is_file():
        return
    try:
        r = client.get(url)
        r.raise_for_status()
    except httpx.HTTPError:
        return  # left out of the gallery; tried again next time
    if r.content[:2] != b"\xff\xd8":
        return
    tmp = dest.with_suffix(".part")
    tmp.write_bytes(r.content)
    tmp.replace(dest)


def class_slides(lesson_id: int) -> list[dict]:
    """The class's slides in the order they first appear, each once, downloading any not on
    disk yet. The image links are public; no login is needed."""
    lessons = [l for l in map(db.lesson, db.class_of(lesson_id) or [lesson_id]) if l]
    jobs = []
    for l in lessons:
        folder = SLIDES_DIR / str(l["id"])
        for s in l.get("slides") or []:
            if s.get("image"):
                jobs.append((s["image"], folder / f"{_name(s['image'])}.jpg"))
    if jobs:
        for folder in {d.parent for _, d in jobs}:
            folder.mkdir(parents=True, exist_ok=True)
        with httpx.Client(timeout=30, follow_redirects=True) as client, ThreadPoolExecutor(6) as pool:
            list(pool.map(lambda j: _fetch(client, *j), jobs))
    out, seen = [], set()
    for part, l in enumerate(lessons):
        for s in sorted(l.get("slides") or [], key=lambda s: s.get("t") or 0):
            if not s.get("image"):
                continue
            name = _name(s["image"])
            p = SLIDES_DIR / str(l["id"]) / f"{name}.jpg"
            if not p.is_file():
                continue
            digest = hashlib.md5(p.read_bytes()).hexdigest()
            if digest in seen:
                continue
            seen.add(digest)
            out.append({"lesson": l["id"], "part": part, "t": s.get("t") or 0, "text": s.get("text") or "",
                        "image": f"/api/slides/{l['id']}/{name}.jpg", "file": p})
    return out


def _jpeg_size(data: bytes) -> tuple[int, int, int]:
    """Width, height and color components, from the JPEG's frame header."""
    i = 2
    while i < len(data) - 9:
        if data[i] != 0xFF:
            i += 1
            continue
        marker = data[i + 1]
        if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
            h, w = struct.unpack(">HH", data[i + 5:i + 9])
            return w, h, data[i + 9]
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
            i += 2
            continue
        i += 2 + struct.unpack(">H", data[i + 2:i + 4])[0]
    raise ValueError("not a JPEG")


def pdf(files: list[Path]) -> bytes:
    """One page per JPEG, the page the size of the image. JPEG goes into PDF as is."""
    objs: list[bytes] = []
    pages = []
    for f in files:
        data = f.read_bytes()
        try:
            w, h, comps = _jpeg_size(data)
        except (ValueError, struct.error):
            continue
        space = {1: "/DeviceGray", 4: "/DeviceCMYK"}.get(comps, "/DeviceRGB")
        objs.append(
            f"<< /Type /XObject /Subtype /Image /Width {w} /Height {h} /ColorSpace {space} "
            f"/BitsPerComponent 8 /Filter /DCTDecode /Length {len(data)} >>\nstream\n".encode() + data + b"\nendstream"
        )
        img = len(objs) + 2  # objects 1 and 2 are the catalog and the page tree
        content = f"q {w} 0 0 {h} 0 0 cm /Im Do Q".encode()
        objs.append(b"<< /Length %d >>\nstream\n" % len(content) + content + b"\nendstream")
        objs.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {w} {h}] /Resources << /XObject << /Im {img} 0 R >> >> "
            f"/Contents {img + 1} 0 R >>".encode()
        )
        pages.append(img + 2)
    kids = " ".join(f"{p} 0 R" for p in pages)
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>", f"<< /Type /Pages /Kids [{kids}] /Count {len(pages)} >>".encode()] + objs
    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = []
    for n, body in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{n} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{o:010d} 00000 n \n".encode() for o in offsets)
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


def clear() -> None:
    shutil.rmtree(SLIDES_DIR, ignore_errors=True)
