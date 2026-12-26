"""Safe, pure-Python multi-format document parsers and SSRF-hardened URL validation."""

from __future__ import annotations

import csv
import io
import ipaddress
import re
import socket
import xml.etree.ElementTree as ET
import zipfile
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

ALLOWED_FORMATS = (
    "pdf",
    "docx",
    "pptx",
    "txt",
    "md",
    "csv",
    "xlsx",
    "png",
    "jpg",
    "jpeg",
)
NON_PDF_FORMATS = tuple(f for f in ALLOWED_FORMATS if f != "pdf")

DEFAULT_MAX_FILES = 200
DEFAULT_MAX_UNCOMPRESSED = 25 * 1024 * 1024
MAX_COMPRESSION_RATIO = 100
MAX_PAGE_CHARS = 4000
MAX_URL_BYTES = 2 * 1024 * 1024
URL_TIMEOUT_SECONDS = 8

_XML_FORBIDDEN_RE = re.compile(r"<!\s*(DOCTYPE|ENTITY)\b", re.IGNORECASE)
_DRIVE_LETTER_RE = re.compile(r"^[a-zA-Z]:")
_METADATA_IPS = frozenset(
    {
        ipaddress.ip_address("169.254.169.254"),
        ipaddress.ip_address("100.100.100.200"),
        ipaddress.ip_address("fd00:ec2::254"),
    }
)
_LOCAL_HOST_SUFFIXES = (".local", ".internal", ".localhost", ".localdomain")


def _safe_entry_name(name: str) -> str:
    if "\x00" in name:
        raise ValueError("Archive contains unsafe filename.")
    normalized = name.replace("\\", "/")
    if (
        normalized.startswith("/")
        or _DRIVE_LETTER_RE.match(normalized)
        or ".." in normalized.split("/")
    ):
        raise ValueError(f"Archive path traversal rejected: {name!r}")
    return normalized


def _safe_zip_members(
    data: bytes,
    max_files: int = DEFAULT_MAX_FILES,
    max_uncompressed: int = DEFAULT_MAX_UNCOMPRESSED,
) -> dict[str, bytes]:
    """Read ZIP archive safely with entry-count, size, ratio, and traversal guards."""
    if not data:
        raise ValueError("Archive is empty.")
    try:
        zf = zipfile.ZipFile(io.BytesIO(data), mode="r")
    except (zipfile.BadZipFile, OSError) as exc:
        raise ValueError("Invalid or corrupted office archive.") from exc

    members: dict[str, bytes] = {}
    total_size = 0
    with zf:
        infos = zf.infolist()
        if len(infos) > max_files:
            raise ValueError(f"Archive exceeds maximum entry count ({max_files}).")
        for info in infos:
            safe_name = _safe_entry_name(info.filename)
            if info.is_dir():
                continue
            if info.file_size > max_uncompressed:
                raise ValueError("Archive entry exceeds uncompressed size limit.")
            if info.compress_size > 0:
                if info.file_size / info.compress_size > MAX_COMPRESSION_RATIO:
                    raise ValueError("Archive compression ratio exceeds safe limit.")
            elif info.file_size > 1024 * 1024:
                raise ValueError("Archive compression ratio exceeds safe limit.")

            remaining = max_uncompressed - total_size
            if remaining < 0:
                raise ValueError("Archive exceeds total uncompressed size limit.")

            chunks: list[bytes] = []
            entry_bytes = 0
            with zf.open(info, mode="r") as stream:
                while True:
                    block = stream.read(65536)
                    if not block:
                        break
                    entry_bytes += len(block)
                    total_size += len(block)
                    if entry_bytes > max_uncompressed or total_size > max_uncompressed:
                        raise ValueError("Archive exceeds uncompressed size limit.")
                    if info.compress_size > 0 and entry_bytes > max(
                        1024 * 1024, info.compress_size * MAX_COMPRESSION_RATIO
                    ):
                        raise ValueError("Archive compression ratio exceeds safe limit.")
                    chunks.append(block)
            members[safe_name] = b"".join(chunks)
    return members


def _safe_xml_text(raw: bytes | str) -> ET.Element:
    """Parse XML after rejecting DOCTYPE/ENTITY declarations (XXE prevention)."""
    text = raw.decode("utf-8", errors="replace") if isinstance(raw, bytes) else raw
    if _XML_FORBIDDEN_RE.search(text):
        raise ValueError("Unsafe XML construct (DOCTYPE/ENTITY) rejected.")
    try:
        return ET.fromstring(text)
    except ET.ParseError as exc:
        raise ValueError("Malformed XML inside document.") from exc


def _chunk_text_to_pages(text: str, max_chars: int = MAX_PAGE_CHARS) -> list[dict]:
    """Split text into logical pages of up to max_chars respecting paragraphs."""
    cleaned = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not cleaned:
        return []

    paragraphs = [p.strip() for p in re.split(r"\n{2,}", cleaned) if p.strip()]
    pages: list[str] = []
    current: list[str] = []
    current_len = 0

    for para in paragraphs:
        if len(para) > max_chars:
            if current:
                pages.append("\n\n".join(current))
                current = []
                current_len = 0
            lines = para.splitlines()
            buf: list[str] = []
            buf_len = 0
            for line in lines:
                piece = line.strip()
                if not piece:
                    continue
                if len(piece) > max_chars:
                    if buf:
                        pages.append("\n".join(buf))
                        buf = []
                        buf_len = 0
                    for start in range(0, len(piece), max_chars):
                        pages.append(piece[start : start + max_chars].strip())
                    continue
                if buf and buf_len + len(piece) + 1 > max_chars:
                    pages.append("\n".join(buf))
                    buf = [piece]
                    buf_len = len(piece)
                else:
                    buf.append(piece)
                    buf_len += len(piece) + (1 if len(buf) > 1 else 0)
            if buf:
                pages.append("\n".join(buf))
            continue

        added = len(para) + (2 if current else 0)
        if current and current_len + added > max_chars:
            pages.append("\n\n".join(current))
            current = [para]
            current_len = len(para)
        else:
            current.append(para)
            current_len += added

    if current:
        pages.append("\n\n".join(current))

    return [
        {"page_number": idx, "content": content}
        for idx, content in enumerate(pages, start=1)
        if content.strip()
    ]


def _local_tag(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _decode_text(data: bytes) -> str:
    if b"\x00" in data[:4096]:
        raise ValueError("Binary content is not valid text.")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("latin-1", errors="replace")


def parse_docx(data: bytes) -> list[dict]:
    """Extract paragraph text from a DOCX archive (word/document.xml)."""
    members = _safe_zip_members(data)
    doc_xml = members.get("word/document.xml")
    if doc_xml is None:
        raise ValueError("DOCX is missing word/document.xml.")
    root = _safe_xml_text(doc_xml)

    paragraphs: list[str] = []
    for elem in root.iter():
        if _local_tag(elem.tag) != "p":
            continue
        parts: list[str] = []
        for child in elem.iter():
            tag = _local_tag(child.tag)
            if tag == "t" and child.text:
                parts.append(child.text)
            elif tag == "tab":
                parts.append("\t")
            elif tag == "br":
                parts.append("\n")
        line = "".join(parts).strip()
        if line:
            paragraphs.append(line)

    if not paragraphs:
        raise ValueError("DOCX contains no readable text.")
    return _chunk_text_to_pages("\n\n".join(paragraphs))


def parse_pptx(data: bytes) -> list[dict]:
    """Extract slide text from a PPTX archive sorted numerically by slide index."""
    members = _safe_zip_members(data)
    slide_re = re.compile(r"^ppt/slides/slide(\d+)\.xml$", re.IGNORECASE)
    slides: list[tuple[int, bytes]] = []
    for name, raw in members.items():
        match = slide_re.match(name)
        if match:
            slides.append((int(match.group(1)), raw))
    if not slides:
        raise ValueError("PPTX contains no slides.")

    slides.sort(key=lambda item: item[0])
    pages: list[dict] = []
    for slide_num, raw in slides:
        root = _safe_xml_text(raw)
        lines: list[str] = []
        for elem in root.iter():
            if _local_tag(elem.tag) != "p":
                continue
            parts = [
                child.text
                for child in elem.iter()
                if _local_tag(child.tag) == "t" and child.text
            ]
            line = " ".join("".join(parts).split())
            if line:
                lines.append(line)
        content = "\n".join(lines).strip()
        if content:
            pages.append({"page_number": slide_num, "content": content})

    if not pages:
        raise ValueError("PPTX slides contain no readable text.")
    return pages


def parse_txt_or_md(data: bytes) -> list[dict]:
    """Decode TXT or Markdown bytes and split into logical pages."""
    text = _decode_text(data)
    pages = _chunk_text_to_pages(text)
    if not pages:
        raise ValueError("Text document is empty.")
    return pages


def _format_table_rows(rows: list[list[str]]) -> list[str]:
    cleaned_rows = [
        [" ".join(str(cell).split()) for cell in row]
        for row in rows
        if any(str(cell).strip() for cell in row)
    ]
    if not cleaned_rows:
        return []
    header = cleaned_rows[0]
    if len(cleaned_rows) == 1:
        return [" | ".join(h for h in header if h)]

    width = max(len(r) for r in cleaned_rows)
    padded_header = [
        (header[i] if i < len(header) and header[i] else f"Column {i + 1}")
        for i in range(width)
    ]
    header_line = " | ".join(padded_header)
    lines: list[str] = []
    for row in cleaned_rows[1:]:
        padded = [row[i] if i < len(row) else "" for i in range(width)]
        if width >= 2:
            lines.append(f"{header_line} :: {' | '.join(padded)}")
        else:
            lines.append(f"{padded_header[0]}: {padded[0]}")
    return lines


def parse_csv(data: bytes) -> list[dict]:
    """Parse CSV into header-aligned rows matching DocuMind's tools.facts() style."""
    text = _decode_text(data)
    reader = csv.reader(io.StringIO(text, newline=""))
    rows = [row for row in reader]
    lines = _format_table_rows(rows)
    if not lines:
        raise ValueError("CSV contains no readable rows.")
    pages = _chunk_text_to_pages("\n".join(lines))
    if not pages:
        raise ValueError("CSV contains no readable rows.")
    return pages


def _col_index(cell_ref: str) -> int:
    letters = "".join(ch for ch in cell_ref if ch.isalpha()).upper()
    idx = 0
    for ch in letters:
        idx = idx * 26 + (ord(ch) - ord("A") + 1)
    return max(0, idx - 1)


def parse_xlsx(data: bytes) -> list[dict]:
    """Extract sheets from an XLSX archive using sharedStrings.xml and sheet XML."""
    members = _safe_zip_members(data)
    shared_strings: list[str] = []
    ss_raw = members.get("xl/sharedStrings.xml")
    if ss_raw is not None:
        ss_root = _safe_xml_text(ss_raw)
        for si in ss_root.iter():
            if _local_tag(si.tag) != "si":
                continue
            parts = [
                t.text for t in si.iter() if _local_tag(t.tag) == "t" and t.text
            ]
            shared_strings.append("".join(parts))

    sheet_re = re.compile(r"^xl/worksheets/sheet(\d+)\.xml$", re.IGNORECASE)
    sheets: list[tuple[int, bytes]] = []
    for name, raw in members.items():
        match = sheet_re.match(name)
        if match:
            sheets.append((int(match.group(1)), raw))
    if not sheets:
        raise ValueError("XLSX contains no worksheets.")

    sheets.sort(key=lambda item: item[0])
    pages: list[dict] = []
    for sheet_num, raw in sheets:
        root = _safe_xml_text(raw)
        rows: list[list[str]] = []
        for row_el in root.iter():
            if _local_tag(row_el.tag) != "row":
                continue
            row_map: dict[int, str] = {}
            max_col = -1
            for cell in row_el:
                if _local_tag(cell.tag) != "c":
                    continue
                ref = cell.attrib.get("r", "")
                col = _col_index(ref) if ref else (max_col + 1)
                max_col = max(max_col, col)
                ctype = cell.attrib.get("t", "")
                value = ""
                if ctype == "s":
                    for child in cell:
                        if _local_tag(child.tag) == "v" and child.text:
                            try:
                                idx = int(child.text.strip())
                                if 0 <= idx < len(shared_strings):
                                    value = shared_strings[idx]
                            except ValueError:
                                value = child.text.strip()
                elif ctype == "inlineStr":
                    value = "".join(
                        t.text
                        for t in cell.iter()
                        if _local_tag(t.tag) == "t" and t.text
                    )
                else:
                    for child in cell:
                        if _local_tag(child.tag) == "v" and child.text:
                            value = child.text
                            break
                row_map[col] = value.strip()
            if max_col >= 0:
                rows.append([row_map.get(i, "") for i in range(max_col + 1)])
        lines = _format_table_rows(rows)
        if lines:
            pages.append({"page_number": sheet_num, "content": "\n".join(lines)})

    if not pages:
        raise ValueError("XLSX contains no readable cells.")
    return pages


def parse_image_ocr(data: bytes, ext: str) -> list[dict]:
    """Validate image magic bytes and attempt local offline OCR if available."""
    norm_ext = ext.lower().lstrip(".")
    if norm_ext == "png":
        if not data.startswith(b"\x89PNG\r\n\x1a\n"):
            raise ValueError("Invalid PNG image header.")
    elif norm_ext in ("jpg", "jpeg"):
        if not data.startswith(b"\xff\xd8\xff"):
            raise ValueError("Invalid JPEG image header.")
    else:
        raise ValueError(f"Unsupported image format: {norm_ext}")

    tessdata = Path(__file__).resolve().parents[1] / "tessdata"
    try:
        import pymupdf as pdf  # type: ignore[import-untyped]

        if not (tessdata / "eng.traineddata").is_file():
            raise ValueError("OCR engine unavailable locally for images.")
        img_doc = pdf.open(stream=data, filetype=norm_ext)
        try:
            rect = img_doc[0].rect
            pdf_bytes = img_doc.convert_to_pdf()
        finally:
            img_doc.close()
        doc = pdf.open(stream=pdf_bytes, filetype="pdf")
        try:
            page = doc[0]
            dpi = int(min(180, max(72, 72 * 1800 / max(1.0, rect.width, rect.height))))
            layer = page.get_textpage_ocr(
                language="eng", dpi=dpi, full=True, tessdata=str(tessdata)
            )
            text = page.get_text("text", textpage=layer, sort=True).strip()
        finally:
            doc.close()
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError("OCR engine unavailable locally for images.") from exc

    if not text:
        raise ValueError("No readable text detected in image.")
    return _chunk_text_to_pages(text)


class _SafeHTMLTextExtractor(HTMLParser):
    _SKIP_TAGS = frozenset(
        {"script", "style", "noscript", "svg", "iframe", "object", "embed", "template"}
    )
    _BLOCK_TAGS = frozenset(
        {
            "p",
            "div",
            "section",
            "article",
            "header",
            "footer",
            "main",
            "aside",
            "h1",
            "h2",
            "h3",
            "h4",
            "h5",
            "h6",
            "li",
            "tr",
            "br",
            "hr",
            "blockquote",
            "pre",
        }
    )

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._skip_depth = 0
        self._parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if t in self._SKIP_TAGS:
            self._skip_depth += 1
            return
        if self._skip_depth == 0 and t in self._BLOCK_TAGS:
            self._parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in self._SKIP_TAGS:
            if self._skip_depth > 0:
                self._skip_depth -= 1
            return
        if self._skip_depth == 0 and t in self._BLOCK_TAGS:
            self._parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._skip_depth == 0 and data:
            self._parts.append(data)

    def get_text(self) -> str:
        raw = "".join(self._parts)
        lines = [" ".join(line.split()) for line in raw.splitlines()]
        cleaned: list[str] = []
        for line in lines:
            if line:
                cleaned.append(line)
            elif cleaned and cleaned[-1] != "":
                cleaned.append("")
        return "\n".join(cleaned).strip()


def parse_url_html(html_text: str) -> list[dict]:
    """Strip scripts/styles/active elements from HTML and return text pages."""
    if not html_text or not html_text.strip():
        raise ValueError("Fetched HTML page is empty.")
    parser = _SafeHTMLTextExtractor()
    parser.feed(html_text)
    parser.close()
    text = parser.get_text()
    pages = _chunk_text_to_pages(text)
    if not pages:
        raise ValueError("No readable text extracted from HTML page.")
    return pages


def _is_forbidden_ip(ip_str: str) -> bool:
    addr = ipaddress.ip_address(ip_str)
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    return bool(
        addr in _METADATA_IPS
        or addr.is_private
        or addr.is_loopback
        or addr.is_link_local
        or addr.is_multicast
        or addr.is_reserved
        or addr.is_unspecified
    )


def validate_safe_url(url: str) -> tuple[str, list[str]]:
    """Enforce HTTPS-only, non-private DNS-resolved URLs for SSRF protection."""
    candidate = (url or "").strip()
    if not candidate:
        raise ValueError("URL is required.")
    parsed = urlsplit(candidate)
    if parsed.scheme.lower() != "https":
        raise ValueError("Only HTTPS URLs are permitted.")
    if parsed.username or parsed.password:
        raise ValueError("URLs containing credentials are not permitted.")
    hostname = (parsed.hostname or "").strip().lower().rstrip(".")
    if not hostname:
        raise ValueError("URL must include a valid hostname.")
    if hostname == "localhost" or hostname.endswith(_LOCAL_HOST_SUFFIXES):
        raise ValueError("Local or internal hostnames are not permitted.")

    # Direct IP literal check before DNS lookup.
    try:
        literal = ipaddress.ip_address(hostname)
        if _is_forbidden_ip(str(literal)):
            raise ValueError("Private, loopback, or reserved IP addresses are blocked.")
        resolved_ips = [str(literal)]
    except ValueError as exc:
        if "blocked" in str(exc):
            raise
        port = parsed.port or 443
        try:
            infos = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
        except socket.gaierror as dns_exc:
            raise ValueError("Could not resolve URL hostname.") from dns_exc
        if not infos:
            raise ValueError("Could not resolve URL hostname.")
        resolved_ips = []
        for info in infos:
            ip_val = info[4][0]
            if _is_forbidden_ip(ip_val):
                raise ValueError(
                    "URL resolves to a private, loopback, or reserved IP address."
                )
            if ip_val not in resolved_ips:
                resolved_ips.append(ip_val)

    normalized = urlunsplit(
        ("https", parsed.netloc, parsed.path or "/", parsed.query, "")
    )
    return normalized, resolved_ips


def ocr_languages() -> list[str]:
    """Return available local OCR language codes without external calls."""
    tess = Path(__file__).resolve().parents[1] / "tessdata"
    if tess.is_dir():
        langs = sorted(p.stem for p in tess.glob("*.traineddata"))
        if langs:
            return langs
    return ["eng"]


def dispatch_format(filename: str, data: bytes) -> tuple[str, list[dict]]:
    """Dispatch a non-PDF file to its safe parser and return (source_format, pages)."""
    ext = Path(filename or "").suffix.lower().lstrip(".")
    if ext not in NON_PDF_FORMATS:
        raise ValueError(
            f"Unsupported format '.{ext}'. Supported: {', '.join(NON_PDF_FORMATS)}."
        )
    if ext == "docx":
        return "docx", parse_docx(data)
    if ext == "pptx":
        return "pptx", parse_pptx(data)
    if ext in ("txt", "md"):
        return ext, parse_txt_or_md(data)
    if ext == "csv":
        return "csv", parse_csv(data)
    if ext == "xlsx":
        return "xlsx", parse_xlsx(data)
    if ext in ("png", "jpg", "jpeg"):
        return ext, parse_image_ocr(data, ext)
    raise ValueError(f"Unsupported format '.{ext}'.")
