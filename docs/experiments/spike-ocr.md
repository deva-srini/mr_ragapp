# Spike: Docling + RapidOCR on the hardest pages

Date: 2026-12-13 · Script: `scripts/spike_ocr.py` · Spec: §5.2–§5.4 · Decision: **go, with five adjustments**

## Question

Before building ingestion on Docling, check that its layout model and RapidOCR handle this book's
pages: browser print-outs of the Gutenberg HTML, scanned at about 120 DPI, with margin side-notes,
inline printed-page markers and figures beside the text.

## Setup

- `docling-slim` 2.158.0 with only the extras needed: `convert-core`, `format-pdf`, `models-local`
  (layout model, needs PyTorch), `feat-ocr-rapidocr-onnx`. No Office/HTML/audio formats, no VLM,
  no EasyOCR or Tesseract. Installed as the optional `ingest` extra, so the API image never
  includes it. Environment size: 1.2 GB (mostly PyTorch).
- Pipeline: OCR on (full page), table structure off, picture crops on. RapidOCR `lang=en`.
- Two arms: RapidOCR `scale` 1.0 and 2.0.
- Pages: 6 (table of contents), 8 (two figures, three side-notes), 21–22 (figures beside text),
  40 (two-panel figure, boxed side-notes), 83 (chart figure).
- Reference for word agreement: a separate macOS Vision OCR pass. It is **not** ground truth
  (it misread page 8's `[2]` marker, for example). The proper accuracy test against the
  Gutenberg text is experiment E1 (P1).

## Results

| PDF page | Seconds (warm) | Blocks | Figures found | Word agreement with Vision OCR (scale 1 / 2) |
|---|---|---|---|---|
| 6 | 2.1 | 80 | 0 | 0.971 / 0.976 |
| 8 | 1.6 | 15 | 2 of 2 | 0.968 / 0.968 |
| 21 | 1.4 | 15 | 2 | 0.943 / 0.941 |
| 22 | 1.1 | 13 | 3 | 0.923 / 0.923 |
| 40 | 1.2 | 12 | 2 of 2 (+1 false, see below) | 0.959 / 0.959 |
| 83 | 1.5 | 9 | 1 of 1 | 0.920 / 0.920 |

The first page took 14 s because the models load on first use. A full 123-page run should take about 3–4 minutes on a laptop CPU.

What worked:
- **Browser header and footer** (print date, title, URL, `n/123`) are classed as page furniture and never appear in the body.
- **Side-notes** come out as separate text blocks in the right margin (x ≥ ~780 of ~990): 13 of 14 on these pages.
- **Figures and captions** are found and cropped, e.g. "FIGS. 30 and 31. The roller towel is a common source of infection…".
- **Headings** (`CHAPTER XIII`, `CARE OF THE EYE AND EAR`) are labelled `section_header`.
- **Printed-page markers** are read correctly. Page 8's `[2]` was right, where Vision OCR said `[3]`. Page 83 has a paragraph that Vision OCR garbled and RapidOCR read cleanly.
- **Scale 2.0 adds nothing** over 1.0.

What needs handling:
1. **Boxed side-note read as a picture.** On page 40, "The loss of sight" (a dashed box) became a tiny `picture` (about 120 × 30) and its text was lost (1 of 14 side-notes).
2. **Marker glued to a paragraph.** `[57]` sometimes starts a paragraph's text instead of being its own block.
3. **Box-border artefacts.** The dashed border leaks a stray character, e.g. "The nature of a igerm".
4. **Caption casing.** OCR writes "FiG." / "FiGs." for "FIG." / "FIGS.".
5. **TOC page numbers are unreliable.** Chapter titles and numbers come out as separate blocks, and some numbers are misread ("III … 2").

## Decision

Go with Docling + RapidOCR at the default scale (1.0) as the P0 OCR setup. Adjustments for T5/T6:

| # | Adjustment | Task |
|---|---|---|
| 1 | Small `picture` items in the right margin (x0 ≥ 0.78 × page width, height < 60): OCR the crop with RapidOCR and treat it as a side-note | T6 |
| 2 | Side-notes = text blocks with x0 ≥ 0.78 × page width; attach each to the paragraph it sits beside (vertical overlap) | T6 |
| 3 | `[n]` as its own block → sets `printed_page`; `^\[\d+\]\s*` at the start of a paragraph → stripped and sets `printed_page` | T6 |
| 4 | Side-note cleanup: drop single stray characters from box borders when the remaining word is a dictionary word | T6 |
| 5 | Check chapters against the TOC by title only, not by page number; keep the header/footer regex as a safety net | T6 |

Also for deployment (T16): the layout model and RapidOCR ONNX models download on first use from Hugging Face. The ingestion image must download them at build time.
