"""OCR data model and backend interface.

Coordinates are stored normalised (0..1) so passes produced at different
upscale factors can be compared and fused. Pixel coordinates are recovered
against the original image when a report is built.

Backends are deliberately small: one call reads one image variant and returns
an :class:`OcrPass`. The pass records the backend name so fusion and reports can
keep per-backend provenance even when several engines read the same image.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # pragma: no cover - typing only
    import numpy as np


@dataclass(frozen=True)
class BBox:
    x: float
    y: float
    width: float
    height: float

    @property
    def right(self) -> float:
        return self.x + self.width

    @property
    def bottom(self) -> float:
        return self.y + self.height

    def vertical_overlap(self, other: "BBox") -> float:
        """Overlap along the reading axis as a fraction of the shorter line."""
        top = max(self.y, other.y)
        bottom = min(self.bottom, other.bottom)
        overlap = max(0.0, bottom - top)
        shortest = max(1e-6, min(self.height, other.height))
        return min(1.0, overlap / shortest)

    def to_pixels(self, width: int, height: int) -> dict[str, int]:
        return {
            "x": int(round(self.x * width)),
            "y": int(round(self.y * height)),
            "w": int(round(self.width * width)),
            "h": int(round(self.height * height)),
        }

    def as_tuple(self) -> tuple[float, float, float, float]:
        return (self.x, self.y, self.width, self.height)


@dataclass(frozen=True)
class OcrWord:
    text: str
    confidence: float
    bbox: BBox
    source: str = "ocr"


@dataclass
class OcrLine:
    text: str
    confidence: float
    bbox: BBox
    words: list[OcrWord] = field(default_factory=list)
    source: str = "ocr"
    support: int = 1
    variant: str = ""

    @property
    def word_count(self) -> int:
        return len(self.words)


@dataclass
class OcrPass:
    variant: str
    psm: int
    lines: list[OcrLine]
    image_width: int
    image_height: int
    duration_ms: float = 0.0
    error: str | None = None
    engine: str = "tesseract"

    @property
    def text(self) -> str:
        return "\n".join(line.text for line in self.lines).rstrip()

    @property
    def word_count(self) -> int:
        return sum(line.word_count for line in self.lines)

    @property
    def line_count(self) -> int:
        return len(self.lines)

    @property
    def mean_confidence(self) -> float:
        total_chars = 0
        weighted = 0.0
        for line in self.lines:
            length = max(1, len(line.text))
            weighted += line.confidence * length
            total_chars += length
        return weighted / total_chars if total_chars else 0.0

    @property
    def has_textual_content(self) -> bool:
        return any(line.text.strip() for line in self.lines)

    @property
    def score(self) -> float:
        """Pass quality heuristic used to pick the fusion baseline.

        Confidence dominates; coverage prevents a single confidently-read
        word from beating a page of useful text.
        """
        if not self.has_textual_content:
            return 0.0
        coverage = 1.0 - pow(2.718281828, -self.word_count / 12.0)
        length_factor = min(1.0, len(self.text) / 80.0)
        return self.mean_confidence * (0.55 + 0.35 * coverage + 0.10 * length_factor)


class OcrEngine(ABC):
    """One OCR backend.

    ``supports_psm`` tells the pipeline whether page-segmentation modes are
    meaningful for this engine. Engines that do not expose them are run once
    per image variant with ``psm=0`` so fusion never treats duplicate passes as
    independent evidence.
    """

    name = "ocr"
    supports_psm = True

    @property
    def version(self) -> str:
        return ""

    @abstractmethod
    def run(self, image: "np.ndarray", variant: str, psm: int) -> OcrPass:
        """Read one image variant and return a pass tagged with this engine."""
        raise NotImplementedError
