"""OCR backend selection.

Set OCR_BACKEND to pick the engine that reads receipts:
  vision (default) Apple Vision OCR + rules, with a small extraction model as a
                   fallback — macOS only
  none             no scanning; /api/upload answers 503 and manual entry still
                   works. What Docker and Linux get, since Apple Vision cannot run
                   there.

The chosen backend's module is imported lazily below. That matters: importing
vision_backend pulls in the pyobjc Vision bindings, which cannot be installed on
Linux, so a top-level import would make the app unstartable inside a container.
"""
import os

from .common import OCRBusyError, OCRImageError, OCRUnavailableError

OCR_BACKEND = os.environ.get("OCR_BACKEND", "vision").strip().lower()

# The MLX-VLM backend was replaced by 'vision', which does the same job in about
# a sixth of the memory. Accept the old name so an existing .env keeps working.
if OCR_BACKEND == "mlx":
    print("OCR_BACKEND=mlx is retired; using 'vision' instead. Update your .env.")
    OCR_BACKEND = "vision"

# The Ollama backend sent the photo to a vision model. It was removed in favour
# of rule-based extraction, which needs Apple Vision's text and so has no
# container equivalent. An old .env still starts, just without scanning.
if OCR_BACKEND == "ollama":
    print("OCR_BACKEND=ollama is retired; scanning is off. Update your .env.")
    OCR_BACKEND = "none"

if OCR_BACKEND == "vision":
    from .vision_backend import extract_receipt_data, shutdown as shutdown_ocr
elif OCR_BACKEND == "none":
    def extract_receipt_data(image_path: str) -> dict:
        raise OCRUnavailableError(
            "Receipt scanning is not available on this server: it needs the macOS "
            "'vision' backend. Enter the transaction manually instead."
        )

    def shutdown_ocr() -> None:
        """Nothing to stop: no OCR engine is running."""
else:
    raise ValueError(
        f"Unknown OCR_BACKEND '{OCR_BACKEND}'. Expected 'vision' or 'none'."
    )

__all__ = [
    "extract_receipt_data",
    "shutdown_ocr",
    "OCRBusyError",
    "OCRImageError",
    "OCRUnavailableError",
    "OCR_BACKEND",
]
