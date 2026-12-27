"""Stand-in for the OCR modules that are not ported. No engine is ever available, so the ported
extractors skip OCR and report pictures and textless pages as not read."""
from types import SimpleNamespace

VISUAL_FLAG_UNEXPLAINED = 0.0


def _unavailable(*_a, **_k):
    raise RuntimeError("OCR is not ported")


engines = SimpleNamespace(tesseract=lambda: (None, None))
targeted = SimpleNamespace(VISUAL_FLAG_UNEXPLAINED=VISUAL_FLAG_UNEXPLAINED, ocr_pdf_page=_unavailable,
                           ocr_image=_unavailable, screened_ok=lambda r: False, public=lambda r: {}, _dedupe=_unavailable)
raster = SimpleNamespace()
