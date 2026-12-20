"""Page-local recursive delimiter splitting with overlap."""

from collections.abc import Iterator


def split(text: str, size: int = 3200, overlap: int = 400) -> Iterator[str]:
    """Approximate four characters per token. Prefer paragraph then sentence breaks."""
    if size <= 2 * overlap or overlap < 0:
        raise ValueError("Invalid window")

    def boundary(separators: list[str]) -> int:
        if not separators:
            return size
        sep = separators[0]
        index = text.rfind(sep, size // 2, size)
        return index + len(sep) if index >= 0 else boundary(separators[1:])

    while len(text) > size:
        cut = boundary(["\n\n", "\n", ". ", " "])
        yield text[:cut]
        text = text[cut - overlap :]
    if text.strip():
        yield text


def chunks(pages: list[str]) -> list[tuple[int, str]]:
    return [(i, part) for i, page in enumerate(pages, 1) for part in split(page)]
