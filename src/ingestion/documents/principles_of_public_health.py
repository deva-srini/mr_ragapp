"""Overrides for "Principles of Public Health" that its profile cannot express (spec §5.0)."""

import re

from ingestion.pipeline import IngestionPipeline

# OCR reads the small capitals of "FIG." in several ways ("FiG.", "FIg."); figure numbering and
# linking expect the printed form.
_CAPTION = re.compile(r"^F[iI][gG]([sS])?\.")


class PrinciplesOfPublicHealthPipeline(IngestionPipeline):
    def normalise_caption(self, text: str) -> str:
        return _CAPTION.sub(lambda m: "FIGS." if m.group(1) else "FIG.", text.strip(), count=1)
