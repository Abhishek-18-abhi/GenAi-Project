"""Labels for locations within imported sources."""

_UNITS = {
    "pptx": "Slide", "xlsx": "Sheet", "csv": "CSV section",
    "url": "Web section", "html": "Web section", "md": "Markdown section",
    "txt": "Text section", "docx": "Word section", "png": "OCR section",
    "jpg": "OCR section", "jpeg": "OCR section",
}


def position(item: dict, source_format=None) -> str:
    fmt = item.get("source_format") or source_format or ""
    unit = _UNITS.get(fmt.lower(), "p.")
    number = item.get("page_number") or item.get("page") or "—"
    return f"{unit} {number}"


def citation(item: dict) -> str:
    name = item.get("filename") or item.get("document") or item.get("document_id")
    if not name:
        return item.get("tag", "")
    return f"{name} · {position(item)}"
