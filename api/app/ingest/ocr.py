"""OCR for image-only slide regions and scanned pages, via the LLM's vision input."""

from app.ai.base import LLM, image_block, supports_vision, text_block

OCR_SYSTEM = (
    "You transcribe images of university lecture slides and exam pages into plain text. "
    "Reproduce all visible text in reading order, including headings, bullet points, "
    "labels, table cells and equations. Write equations in LaTeX between $...$. "
    "Describe a diagram or plot in one short bracketed line, e.g. [Plot: PDF of a normal "
    "distribution]. Output only the transcription, with no commentary."
)
OCR_INSTRUCTION = "Transcribe this slide region."


def ocr_image(llm: LLM, png: bytes, max_tokens: int = 4096) -> str | None:
    """Transcribed text, or None when the model has no vision (e.g. the default FakeLLM)."""
    if not supports_vision(llm):
        return None
    result = llm.generate(
        system=OCR_SYSTEM,
        prompt=[image_block(png), text_block(OCR_INSTRUCTION)],
        tier="fast",
        max_tokens=max_tokens,
    )
    return result.text.strip()
