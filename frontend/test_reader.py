"""Reader interaction with a synthetic page and no external network."""

from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from components.reader import viewport
from PIL import Image
from streamlit.testing.v1 import AppTest


def test_viewport_pans_after_clockwise_rotation():
    image = Image.new("RGB", (100, 60), "red")
    image.paste("blue", (0, 0, 100, 30))
    left = viewport(image, 90, 200, 0)
    right = viewport(image, 90, 200, 100)
    assert left.size == right.size == (30, 100)
    assert left.getpixel((0, 0)) == (255, 0, 0)
    assert right.getpixel((0, 0)) == (0, 0, 255)


def test_reader():
    image = Image.new("RGB", (100, 60), "red")
    raw = BytesIO()
    image.save(raw, format="JPEG")
    doc = {
        "id": "a",
        "filename": "demo.pdf",
        "page_count": 3,
        "last_page": 2,
        "status": "ready",
    }
    calls = []

    def optional(method, path, **kwargs):
        calls.append((method, path, kwargs.get("json")))
        if method == "POST":
            return {"ok": True}
        if path.startswith("intelligence/"):
            return {"content": "Imported paragraph"}
        return {
            "documents/a/pages/2": raw.getvalue(),
            "documents/a/pages/3": b"broken",
        }.get(path)

    def api(method, path):
        return [doc] if path == "documents" else []

    with (
        patch("utils.api_client.api", api),
        patch("utils.api_client.api_optional", optional),
        patch("components.reader.api_optional", optional),
    ):
        ui = AppTest.from_file(
            str(Path(__file__).parent / "pages/4_Chat.py"), default_timeout=45
        )
        ui.session_state["focus"] = "a"
        ui.run()
        ui.toggle(key="read_a").set_value(True).run()
        assert not ui.exception and ui.chat_input and not ui.warning
        assert ("POST", "documents/a/open", {"last_page": 2}) in calls
        next(x for x in ui.selectbox if x.label == "Rotate").set_value(90).run()
        next(x for x in ui.selectbox if x.label == "Zoom").set_value(150).run()
        assert not ui.exception and ui.slider
        assert calls.count(("GET", "documents/a/pages/2", None)) == 1
        ui.number_input(key="reader_page_a").set_value(3).run()
        assert ui.warning and ui.chat_input and not ui.exception
        assert "reader_page_cache" not in ui.session_state
        assert ("POST", "documents/a/open", {"last_page": 3}) not in calls
        ui.number_input(key="reader_page_a").set_value(1).run()
        assert ui.warning and ui.chat_input and not ui.exception
        doc["source_format"] = "txt"
        ui.run()
        assert any(t.value == "Imported paragraph" for t in ui.text)
        assert not ui.exception
