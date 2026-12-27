"""Offline tests of Phase 8 worker boundaries and HTTPS transport."""

import io
import socket
import subprocess
import zipfile
from unittest.mock import MagicMock, patch

import pymupdf
import pytest
from app.services import format_parser as parser


def package(entries):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as archive:
        for name, value in entries.items():
            archive.writestr(name, value)
    return stream.getvalue()


@pytest.mark.parametrize(
    ("extension", "data", "expected"),
    [
        ("txt", "Café".encode(), "Café"),
        ("md", b"# Orchid", "# Orchid"),
        ("csv", b"Plant,Price\nOrchid,7", "Plant | Price :: Orchid | 7"),
        (
            "docx",
            package({"word/document.xml": "<document><p><t>Orchid</t></p></document>"}),
            "Orchid",
        ),
    ],
)
def test_isolated_files(extension, data, expected):
    assert parser.dispatch_isolated("report." + extension, data) == (
        extension,
        [{"page_number": 1, "content": expected}],
    )


@pytest.mark.parametrize("extension", ["pptx", "xlsx"])
def test_isolated_office_uses_display_order_and_skips_unreferenced_parts(extension):
    if extension == "pptx":
        folder, manifest, tag, prefix = "ppt", "presentation", "sldId", "slides/slide"
        template = "<sld><p><t>{}</t></p></sld>"
    else:
        folder, manifest, tag, prefix = "xl", "workbook", "sheet", "worksheets/sheet"
        template = (
            "<worksheet><sheetData><row><c><v>{}</v></c></row></sheetData></worksheet>"
        )
    entries = {
        f"{folder}/{manifest}.xml": (
            f'<{manifest} xmlns:r="urn:rel"><{tag} r:id="b"/><{tag} r:id="a"/></{manifest}>'
        ),
        f"{folder}/_rels/{manifest}.xml.rels": (
            f'<Relationships><Relationship Id="a" Target="{prefix}1.xml"/>'
            f'<Relationship Id="b" Target="/{folder}/{prefix}2.xml"/></Relationships>'
        ),
    }
    for n in range(1, 4):
        entries[f"{folder}/{prefix}{n}.xml"] = template.format(n)
    assert parser.dispatch_isolated("report." + extension, package(entries)) == (
        extension,
        [{"page_number": 1, "content": "2"}, {"page_number": 2, "content": "1"}],
    )


@pytest.mark.parametrize("extension", ["png", "jpg", "jpeg"])
def test_isolated_local_ocr(extension):
    with pymupdf.open() as doc:
        page = doc.new_page(width=400, height=110)
        page.insert_text((20, 65), "Orchid Research", fontsize=38)
        data = page.get_pixmap(dpi=144).tobytes(extension)
    fmt, pages = parser.dispatch_isolated("image." + extension, data)
    assert fmt == extension
    assert "orchid" in pages[0]["content"].lower()


def test_ocr_pixel_limit_precedes_document_conversion():
    data = pymupdf.Pixmap(pymupdf.csRGB, (0, 0, 10, 10), False)
    data.clear_with(255)
    with patch.object(
        pymupdf.Page, "get_image_info", return_value=[{"width": 5000, "height": 5000}]
    ):
        with pytest.raises(ValueError, match="pixels"):
            parser.parse_image_ocr(data.tobytes(), "png")


def test_isolated_html_preserves_visible_text_after_void_element():
    html = "<embed src='unused'><p>Orchid</p><script>hidden</script>"
    assert parser.parse_html_isolated(html) == [{"page_number": 1, "content": "Orchid"}]


def test_worker_limits_and_secret_exclusion(monkeypatch):
    monkeypatch.setenv("JWT_SECRET", "test-only")
    with patch.object(
        subprocess, "run", side_effect=subprocess.TimeoutExpired("worker", 8)
    ) as run:
        for _ in range(3):  # A failed import must release the worker slot.
            with pytest.raises(ValueError, match="processing limits"):
                parser.fetch_safe_html("https://example.org")
        assert "JWT_SECRET" not in run.call_args.kwargs["env"]
        assert run.call_args.kwargs["timeout"] == parser.URL_TIMEOUT_SECONDS
        monkeypatch.setattr(parser, "MAX_UPLOAD", 2)
        with pytest.raises(ValueError, match="extraction limit"):
            parser.dispatch_isolated("large.txt", b"abc")
        assert run.call_count == 3


def test_parser_expansion_guards():
    with pytest.raises(ValueError, match="complexity"):
        parser._safe_xml_text("<a>" * 65 + "</a>" * 65)
    with pytest.raises(ValueError, match="expansion"):
        parser.parse_csv(b"h" * 2000 + b"\n1" * 700)
    with pytest.raises(ValueError, match="Binary"):
        parser.dispatch_isolated("text.md", b"PK\x03\x04")
    with pytest.raises(ValueError, match="Active Office"):
        parser.parse_docx(package({"word/vbaProject.bin": b"x"}))
    with pytest.raises(ValueError, match="shared string index"):
        parser.parse_xlsx(
            package(
                {
                    "xl/worksheets/sheet1.xml": '<worksheet><row><c t="s"><v>2</v></c></row></worksheet>'
                }
            )
        )


@pytest.mark.parametrize("address", ["93.184.216.34", "2001:4860:4860::8888"])
def test_pinned_socket_keeps_tls_hostname(address):
    with patch("socket.socket") as create, patch("ssl.create_default_context") as tls:
        conn = parser._PinnedHTTPS("example.org", address)
        conn.connect()
        sock = create.return_value.__enter__.return_value
        sock.connect.assert_called_once_with((address, 443))
        tls.return_value.wrap_socket.assert_called_once_with(
            sock, server_hostname="example.org"
        )
        if ":" in address:
            literal = parser._PinnedHTTPS(address, address)
            assert (literal.host, literal.port) == (address, 443)


def response(status=200, **headers):
    resp = MagicMock()
    resp.__enter__.return_value = resp
    resp.status = status
    resp.getheader.side_effect = headers.get
    return resp


def test_redirect_revalidates_dns_and_blocks_mixed_answers():
    public = (socket.AF_INET, 1, 6, "", ("93.184.216.34", 443))
    private = (socket.AF_INET, 1, 6, "", ("10.0.0.1", 443))
    with patch(
        "socket.getaddrinfo", side_effect=[[public], [public, private]]
    ) as resolve:
        with patch.object(parser, "_PinnedHTTPS") as connect:
            connect.return_value.getresponse.return_value = response(
                302, Location="/new"
            )
            with pytest.raises(ValueError, match="private"):
                parser._fetch_html("https://example.org/path", 3)
            connect.assert_called_once_with("example.org", "93.184.216.34")
            assert resolve.call_count == 2


def test_fetch_limits_and_success():
    with patch.object(parser, "_PinnedHTTPS") as connect:
        resp = response(**{"Content-Type": "text/html; charset=utf-8"})
        connect.return_value.getresponse.return_value = resp
        resp.read.return_value = b"Orchid"
        url = "https://93.184.216.34/"
        assert parser._fetch_html(url, 0) == (url, "Orchid")
        resp.read.assert_called_once_with(parser.MAX_URL_BYTES + 1)
        resp.read.return_value = b"x" * (parser.MAX_URL_BYTES + 1)
        with pytest.raises(ValueError, match="2 MB"):
            parser._fetch_html(url, 0)
        connect.return_value.getresponse.return_value = response(302, Location="/loop")
        with pytest.raises(ValueError, match="redirects"):
            parser._fetch_html(url, 1)


@pytest.mark.parametrize(
    "url",
    [
        "https://example.org:8080/",
        "https://[::ffff:127.0.0.1]/",
        "https://100.64.0.1/",
        "https://[2002:7f00:1::]/",
        "https://user@example.org/",
    ],
)
def test_invalid_destinations_rejected_before_resolution(url):
    with patch("socket.getaddrinfo") as resolve:
        with pytest.raises(ValueError):
            parser.validate_safe_url(url)
        resolve.assert_not_called()
