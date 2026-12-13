"""Write tests/fixtures/pdf/generic_sample.pdf: a small born-digital PDF (text layer, no scans,
numbered headings, running header and page numbers), laid out nothing like the book. Used to
check that the generic pipeline handles a document with only a minimal profile (spec §5.0).

    uv run python scripts/make_generic_sample.py
"""

import textwrap
from pathlib import Path

OUT = Path(__file__).parents[1] / "tests" / "fixtures" / "pdf" / "generic_sample.pdf"
WIDTH, HEIGHT = 595, 842  # A4 in points

PAGES = [
    [
        ("title", "Field Notes on Safe Drinking Water"),
        ("heading", "1 Sources of water"),
        (
            "body",
            "Water for drinking may come from a spring, a deep well, a river or a rain tank. "
            "Springs and deep wells are usually the safest, because the soil filters the water "
            "on its way down. Rivers carry whatever is washed into them upstream.",
        ),
        (
            "body",
            "A shallow well near a stable or a privy is dangerous. Dirty water soaks through "
            "the ground and reaches the well before the soil can clean it.",
        ),
        ("heading", "2 Boiling"),
        (
            "body",
            "Boiling water for five minutes kills the germs that cause typhoid fever and "
            "cholera. Let it cool in the same covered pot, and do not pour it into an unwashed "
            "jug afterwards.",
        ),
    ],
    [
        ("heading", "3 Storage"),
        (
            "body",
            "Keep drinking water in a clean jar with a lid, in a cool place. Use a long-handled "
            "dipper so that hands never touch the water. Empty and scrub the jar once a week.",
        ),
        (
            "body",
            "Never leave a bucket of water uncovered in a kitchen, where dust and flies can "
            "reach it.",
        ),
    ],
]
STYLE = {"title": (20, 28), "heading": (14, 22), "body": (11, 15)}  # font size, line height


def _escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _content(page_no: int, items: list[tuple[str, str]]) -> bytes:
    ops = ["BT", "/F1 9 Tf", f"1 0 0 1 72 {HEIGHT - 40} Tm", "(Field Notes - draft) Tj", "ET"]
    y = HEIGHT - 90
    for kind, text in items:
        size, leading = STYLE[kind]
        font = "/F2" if kind != "body" else "/F1"
        y -= 10 if kind != "body" else 4
        for line in textwrap.wrap(text, 80 if kind == "body" else 60):
            ops += ["BT", f"{font} {size} Tf", f"1 0 0 1 72 {y} Tm", f"({_escape(line)}) Tj", "ET"]
            y -= leading
        y -= 8
    ops += ["BT", "/F1 9 Tf", f"1 0 0 1 {WIDTH // 2} 40 Tm", f"({page_no}) Tj", "ET"]
    return "\n".join(ops).encode()


def build() -> bytes:
    objects: list[bytes] = []
    page_ids = [5 + 2 * i for i in range(len(PAGES))]
    objects.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    kids = " ".join(f"{i} 0 R" for i in page_ids)
    objects.append(f"<< /Type /Pages /Kids [{kids}] /Count {len(PAGES)} >>".encode())
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold >>")
    for n, items in enumerate(PAGES, start=1):
        content_id = page_ids[n - 1] + 1
        page = (
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {WIDTH} {HEIGHT}] "
            f"/Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> /Contents {content_id} 0 R >>"
        )
        objects.append(page.encode())
        stream = _content(n, items)
        objects.append(
            b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream"
        )
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{o:010d} 00000 n \n".encode() for o in offsets)
    out += (
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    )
    return bytes(out)


if __name__ == "__main__":
    OUT.write_bytes(build())
    print(f"wrote {OUT} ({OUT.stat().st_size} bytes)")
