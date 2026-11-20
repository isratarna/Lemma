"""Split slide text into search chunks. Most slides are a single chunk."""

MAX_CHARS = 1200
OVERLAP = 150


def chunk_slide(title: str | None, text: str) -> list[str]:
    body = text.strip()
    head = (title or "").strip()
    full = body if head and body.startswith(head) else f"{head}\n{body}".strip()
    if not full:
        return []
    if len(full) <= MAX_CHARS:
        return [full]
    chunks: list[str] = []
    start = 0
    while start < len(full):
        end = min(len(full), start + MAX_CHARS)
        if end < len(full):
            # Prefer to break at a line or sentence boundary.
            cut = max(full.rfind("\n", start, end), full.rfind(". ", start, end))
            if cut > start + MAX_CHARS // 2:
                end = cut + 1
        piece = full[start:end].strip()
        # Repeat the title in every chunk so each one is self-describing.
        chunks.append(piece if start == 0 or not head else f"{head}\n{piece}")
        if end >= len(full):
            break
        start = max(end - OVERLAP, start + 1)
    return chunks
