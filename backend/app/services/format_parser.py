"""Safe, pure-Python multi-format document parsers and SSRF-hardened URL validation."""

from __future__ import annotations

import csv
import http.client
import io
import ipaddress
import json
import os
import posixpath
import re
import socket
import ssl
import subprocess
import sys
import xml.etree.ElementTree as ET
import zipfile
from contextlib import closing, redirect_stdout
from html.parser import HTMLParser
from pathlib import Path
from threading import BoundedSemaphore
from urllib.parse import quote, urljoin, urlsplit, urlunsplit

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
MAX_TEXT = 1_200_000
MAX_UPLOAD = 50 * 1024**2
MAX_COLUMNS = 1024
MAX_CELLS = 200_000
_WORKERS = BoundedSemaphore(2)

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
    if not data.startswith(b"PK\x03\x04"):
        raise ValueError("Invalid office archive signature.")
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
        seen = set()
        for info in infos:
            safe_name = _safe_entry_name(info.orig_filename)
            key = safe_name.casefold()
            if key in seen or info.flag_bits & 1 or (info.external_attr >> 16) & 0o170000 == 0o120000:
                raise ValueError("Duplicate, encrypted or linked archive member.")
            seen.add(key)
            if info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                raise ValueError("Unsupported office archive compression.")
            if key.endswith("vbaproject.bin") or "/activex/" in key:
                raise ValueError("Active Office content is not supported.")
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
            if info.file_size > remaining:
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


class _BoundedTree(ET.TreeBuilder):
    depth = 0
    nodes = 0

    def start(self, tag, attrs):
        self.depth += 1
        self.nodes += 1
        if self.depth > 64 or self.nodes > 300_000:
            raise ValueError("Office XML exceeds complexity limits.")
        return super().start(tag, attrs)

    def end(self, tag):
        self.depth -= 1
        return super().end(tag)


def _safe_xml_text(raw: bytes | str) -> ET.Element:
    """Parse XML after rejecting DOCTYPE/ENTITY declarations (XXE prevention)."""
    text = raw.decode("utf-8-sig") if isinstance(raw, bytes) else raw
    if "\x00" in text:
        raise ValueError("Invalid XML encoding.")
    if _XML_FORBIDDEN_RE.search(text):
        raise ValueError("Unsafe XML construct (DOCTYPE/ENTITY) rejected.")
    try:
        return ET.fromstring(text, parser=ET.XMLParser(target=_BoundedTree()))
    except ET.ParseError as exc:
        raise ValueError("Malformed XML inside document.") from exc


def _chunk_text_to_pages(text: str, max_chars: int = MAX_PAGE_CHARS) -> list[dict]:
    """Split text into logical pages of up to max_chars respecting paragraphs."""
    if len(text) > MAX_TEXT:
        raise ValueError("Extracted text exceeds indexing limit.")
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
    if data.startswith((b"%PDF-", b"PK\x03\x04", b"\xff\xd8\xff", b"MZ\x90")) or re.search(
        rb"[\x00-\x08\x0b\x0e-\x1f\x7f]", data
    ):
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
    if _local_tag(root.tag) != "document":
        raise ValueError("Invalid DOCX root.")

    paragraphs: list[str] = []
    size = 0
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
            size += len(line) + 2
            if size > MAX_TEXT:
                raise ValueError("DOCX exceeds text limit.")
            paragraphs.append(line)

    if not paragraphs:
        raise ValueError("DOCX contains no readable text.")
    return _chunk_text_to_pages("\n\n".join(paragraphs))


def _ordered_parts(members: dict[str, bytes], *, slides: bool) -> list[tuple[int, bytes]]:
    """Use the displayed order, ignoring unreferenced parts in complete packages."""
    folder, manifest, item, prefix = (
        ("ppt", "presentation.xml", "sldId", "ppt/slides/slide")
        if slides else ("xl", "workbook.xml", "sheet", "xl/worksheets/sheet")
    )
    pattern = re.compile(rf"{prefix}([1-9][0-9]{{0,2}})\.xml")
    index = members.get(f"{folder}/{manifest}")
    if index is None:
        return sorted((int(m[1]), raw) for name, raw in members.items()
                      if (m := pattern.fullmatch(name)))
    rels = _safe_xml_text(members.get(f"{folder}/_rels/{manifest}.rels", b""))
    targets = {
        node.get("Id"): posixpath.normpath(posixpath.join(folder, node.get("Target", ""))).lstrip("/")
        for node in rels if node.get("TargetMode", "Internal") == "Internal" and node.get("Id")
    }
    parts = []
    seen = set()
    for node in _safe_xml_text(index).iter():
        if _local_tag(node.tag) != item:
            continue
        rid = next((v for k, v in node.attrib.items() if k.endswith("}id")), None)
        name = targets.get(rid, "")
        if not pattern.fullmatch(name) or name not in members or name in seen:
            raise ValueError("Invalid office part reference.")
        seen.add(name)
        parts.append((len(parts) + 1, members[name]))
    return parts


def parse_pptx(data: bytes) -> list[dict]:
    """Extract slides in presentation order."""
    slides = _ordered_parts(_safe_zip_members(data), slides=True)
    if not slides:
        raise ValueError("PPTX contains no slides.")

    size = 0
    pages: list[dict] = []
    for slide_num, raw in slides:
        root = _safe_xml_text(raw)
        if _local_tag(root.tag) != "sld":
            raise ValueError("Invalid slide root.")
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
                size += len(line) + 1
                if size > MAX_TEXT:
                    raise ValueError("Presentation exceeds text limit.")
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
    if width * len(cleaned_rows) > MAX_CELLS or len(header_line) * (len(cleaned_rows)-1) > MAX_TEXT:
        raise ValueError("Table exceeds expansion limit.")
    lines: list[str] = []
    size = 0
    for row in cleaned_rows[1:]:
        padded = [row[i] if i < len(row) else "" for i in range(width)]
        if width >= 2:
            lines.append(f"{header_line} :: {' | '.join(padded)}")
        else:
            lines.append(f"{padded_header[0]}: {padded[0]}")
        size += len(lines[-1]) + 1
        if size > MAX_TEXT:
            raise ValueError("Table exceeds expansion limit.")
    return lines


def parse_csv(data: bytes) -> list[dict]:
    """Parse CSV into header-aligned rows matching DocuMind's tools.facts() style."""
    text = _decode_text(data)
    if len(text) > MAX_TEXT:
        raise ValueError("CSV exceeds text limit.")
    reader = csv.reader(io.StringIO(text, newline=""), strict=True)
    rows = []
    cells = 0
    try:
        for row in reader:
            if not row:
                continue
            cells += len(row)
            if len(row) > MAX_COLUMNS or cells > MAX_CELLS:
                raise ValueError("CSV exceeds table limits.")
            rows.append(row)
    except csv.Error as exc:
        raise ValueError("Malformed CSV or oversized field.") from exc
    lines = _format_table_rows(rows)
    if not lines:
        raise ValueError("CSV contains no readable rows.")
    pages = _chunk_text_to_pages("\n".join(lines))
    if not pages:
        raise ValueError("CSV contains no readable rows.")
    return pages


def _col_index(cell_ref: str) -> int:
    match = re.fullmatch(r"([A-Za-z]{1,3})[1-9][0-9]{0,6}", cell_ref)
    if not match:
        raise ValueError("Invalid spreadsheet cell reference.")
    letters = match[1].upper()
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
        if _local_tag(ss_root.tag) != "sst":
            raise ValueError("Invalid shared strings root.")
        for si in ss_root:
            if _local_tag(si.tag) != "si":
                continue
            parts = [
                t.text for t in si.iter() if _local_tag(t.tag) == "t" and t.text
            ]
            shared_strings.append("".join(parts))

    sheets = _ordered_parts(members, slides=False)
    if not sheets:
        raise ValueError("XLSX contains no worksheets.")

    cells = size = output_size = 0
    pages: list[dict] = []
    for sheet_num, raw in sheets:
        root = _safe_xml_text(raw)
        if _local_tag(root.tag) != "worksheet":
            raise ValueError("Invalid worksheet root.")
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
                if col >= MAX_COLUMNS or col in row_map:
                    raise ValueError("Invalid or oversized worksheet column.")
                max_col = max(max_col, col)
                ctype = cell.attrib.get("t", "")
                value = ""
                if ctype == "s":
                    for child in cell:
                        if _local_tag(child.tag) == "v" and child.text:
                            try:
                                idx = int(child.text.strip())
                            except ValueError:
                                raise ValueError("Invalid shared string index.") from None
                            if not 0 <= idx < len(shared_strings):
                                raise ValueError("Invalid shared string index.")
                            value = shared_strings[idx]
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
                size += len(value)
                if size > MAX_TEXT:
                    raise ValueError("Worksheet exceeds text limit.")
                row_map[col] = value.strip()
            if max_col >= 0:
                cells += max_col + 1
                if cells > MAX_CELLS:
                    raise ValueError("Worksheet exceeds cell limit.")
                rows.append([row_map.get(i, "") for i in range(max_col + 1)])
        lines = _format_table_rows(rows)
        if lines:
            output_size += sum(len(line) + 1 for line in lines)
            if output_size > MAX_TEXT:
                raise ValueError("Workbook exceeds text limit.")
            pages.append({"page_number": sheet_num, "content": "\n".join(lines)})

    if not pages:
        raise ValueError("XLSX contains no readable cells.")
    return pages


def parse_image_ocr(data: bytes, ext: str, language: str = "eng") -> list[dict]:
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

        languages = language.split("+")
        if len(languages) > 3 or not set(languages).issubset(ocr_languages()):
            raise ValueError("Select up to three installed OCR languages.")
        img_doc = pdf.open(stream=data, filetype=norm_ext)
        try:
            rect = img_doc[0].rect
            if rect.width * rect.height > 24_000_000:
                raise ValueError("Image too large for OCR. Reduce its resolution.")
            images = img_doc[0].get_image_info()
            if not images or sum(i["width"] * i["height"] for i in images) > 24_000_000:
                raise ValueError("Invalid image or too many pixels for OCR.")
            pdf_bytes = img_doc.convert_to_pdf()
        finally:
            img_doc.close()
        doc = pdf.open(stream=pdf_bytes, filetype="pdf")
        try:
            page = doc[0]
            dpi = int(min(180, max(72, 72 * 1800 / max(1.0, rect.width, rect.height))))
            layer = page.get_textpage_ocr(
                language=language, dpi=dpi, full=True, tessdata=str(tessdata)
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
        {"script", "style", "noscript", "svg", "iframe", "object", "template"}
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
        not addr.is_global
        or addr in _METADATA_IPS
        or (addr.version == 6 and (addr.is_site_local or addr.sixtofour or addr.teredo))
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
    if not candidate or len(candidate) > 2048 or re.search(r"[\x00-\x20\x7f\\]", candidate):
        raise ValueError("Invalid URL.")
    parsed = urlsplit(candidate)
    if parsed.scheme.lower() != "https":
        raise ValueError("Only HTTPS URLs are permitted.")
    if "@" in parsed.netloc or "%" in parsed.netloc or parsed.port not in (None, 443):
        raise ValueError("Only HTTPS port 443 without credentials is permitted.")
    hostname = (parsed.hostname or "").encode("idna").decode().lower().rstrip(".")
    if not hostname:
        raise ValueError("URL must include a valid hostname.")
    if hostname == "localhost" or hostname.endswith(_LOCAL_HOST_SUFFIXES):
        raise ValueError("Local or internal hostnames are not permitted.")

    # Direct IP literal check before DNS lookup.
    try:
        literal = ipaddress.ip_address(hostname)
        resolved_ips = [str(literal)]
    except ValueError:
        if "." not in hostname or not re.fullmatch(r"[a-z0-9.-]+", hostname):
            raise ValueError("Invalid public hostname.") from None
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
            if ip_val not in resolved_ips:
                resolved_ips.append(ip_val)
    if any(_is_forbidden_ip(ip) for ip in resolved_ips):
        raise ValueError("URL resolves to a private, loopback, or reserved IP address.")
    authority = f"[{hostname}]" if ":" in hostname else hostname
    normalized = urlunsplit(
        ("https", authority, parsed.path or "/", parsed.query, "")
    )
    return normalized, resolved_ips


def ocr_languages() -> list[str]:
    """Return available local OCR language codes without external calls."""
    tess = Path(__file__).resolve().parents[1] / "tessdata"
    return sorted(
        p.stem for p in tess.glob("*.traineddata")
        if p.is_file() and re.fullmatch(r"[a-zA-Z_]+", p.stem)
    )


def dispatch_format(filename: str, data: bytes, ocr_language: str = "eng") -> tuple[str, list[dict]]:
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
        return ext, parse_image_ocr(data, ext, ocr_language)
    raise ValueError(f"Unsupported format '.{ext}'.")


class _PinnedHTTPS(http.client.HTTPSConnection):
    """Use one validated address, keeping the hostname for TLS and Host."""

    def __init__(self, host: str, address: str):
        super().__init__(host, port=443, timeout=URL_TIMEOUT_SECONDS, context=ssl.create_default_context())
        self.address = address

    def connect(self):
        family = socket.AF_INET6 if ":" in self.address else socket.AF_INET
        with socket.socket(family, socket.SOCK_STREAM) as sock:
            sock.settimeout(self.timeout)
            sock.connect((self.address, 443))
            self.sock = self._context.wrap_socket(sock, server_hostname=self.host)


def _fetch_html(url: str, max_redirects: int) -> tuple[str, str]:
    for _ in range(max_redirects + 1):
        normalized, addresses = validate_safe_url(url)
        parsed = urlsplit(normalized)
        target = quote(urlunsplit(("", "", parsed.path, parsed.query, "")), safe="/%?&=+;,:@!$'()*~-")
        with closing(_PinnedHTTPS(parsed.hostname, addresses[0])) as conn:
            conn.request("GET", target, headers={"User-Agent": "DocuMindBot/1.0"})
            with conn.getresponse() as resp:
                if resp.status in (301, 302, 303, 307, 308):
                    location = resp.getheader("Location")
                    if not location:
                        raise ValueError("Redirect missing location.")
                    url = urljoin(normalized, location)
                    continue
                if resp.status != 200:
                    raise ValueError(f"Remote server returned HTTP {resp.status}.")
                mime = resp.getheader("Content-Type", "").partition(";")[0].strip().lower()
                if mime not in ("text/html", "application/xhtml+xml", "text/plain"):
                    raise ValueError("URL must return HTML or plain text.")
                if resp.getheader("Content-Encoding", "identity").lower() != "identity":
                    raise ValueError("Encoded responses are unsupported.")
                data = resp.read(MAX_URL_BYTES + 1)
                if len(data) > MAX_URL_BYTES:
                    raise ValueError("Remote page exceeds 2 MB limit.")
                return normalized, _decode_text(data)
    raise ValueError("Too many redirects while fetching URL.")


def _isolated(action: str, data: bytes, *args):
    if len(data) > MAX_UPLOAD:
        raise ValueError("File exceeds extraction limit.")
    if not _WORKERS.acquire(timeout=5):
        raise ValueError("Parser busy. Retry later.")
    try:
        env = {k: v for k, v in os.environ.items()
               if k.upper() in {"SYSTEMROOT", "PATH", "TEMP", "TMP", "LD_LIBRARY_PATH"}}
        env["OMP_THREAD_LIMIT"] = "1"
        # Include packages supplied by the host bootstrap in serverless deployments.
        paths = [p for p in sys.path if p and os.path.isabs(p)]
        header = json.dumps([action, args, paths]).encode() + b"\n"
        result = subprocess.run(
            [sys.executable, "-I", str(Path(__file__).resolve())],
            input=header + data, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            env=env, timeout=URL_TIMEOUT_SECONDS if action == "fetch" else 24,
            check=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        response = json.loads(result.stdout)
    except (subprocess.SubprocessError, OSError, ValueError) as exc:
        raise ValueError("Import failed or exceeded safe processing limits.") from exc
    finally:
        _WORKERS.release()
    if "error" in response:
        raise ValueError(response["error"])
    return response["result"]


def dispatch_isolated(filename: str, data: bytes, ocr_language: str = "eng") -> tuple[str, list[dict]]:
    if len(ocr_language) > 100:
        raise ValueError("Invalid OCR language.")
    fmt, pages = _isolated("file", data, filename, ocr_language)
    return fmt, pages


def fetch_safe_html(url: str, max_redirects: int = 3) -> tuple[str, str]:
    normalized, html = _isolated("fetch", url.encode(), min(3, max_redirects))
    return normalized, html


def parse_html_isolated(html_text: str) -> list[dict]:
    return _isolated("html", html_text.encode())


def _child():
    if sys.platform == "linux":
        import resource

        resource.setrlimit(resource.RLIMIT_AS, (768 * 1024**2, 768 * 1024**2))
        resource.setrlimit(resource.RLIMIT_CPU, (15, 16))
    action, args, paths = json.loads(sys.stdin.buffer.readline())
    sys.path.extend(paths)
    data = sys.stdin.buffer.read()
    if action == "fetch":
        return _fetch_html(data.decode(), *args)

    def offline(event, args):
        if event in ("socket.connect", "socket.getaddrinfo", "subprocess.Popen", "os.system"):
            raise PermissionError("Offline extraction only.")

    sys.addaudithook(offline)
    if action == "html":
        return parse_url_html(data.decode())
    filename, language = args
    return dispatch_format(filename, data, language)


if __name__ == "__main__":
    with redirect_stdout(sys.stderr):
        try:
            payload = {"result": _child()}
        except (UnicodeError, OSError, http.client.HTTPException, zipfile.BadZipFile):
            payload = {"error": "Unable to read document or remote page."}
        except ValueError as exc:
            payload = {"error": str(exc)[:180]}
    sys.stdout.buffer.write(json.dumps(payload, ensure_ascii=False).encode())
