"""Cache pinned public ONNX assets in the ephemeral function filesystem."""

import hashlib
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Lock

import httpx

lock = Lock()


def decoder(url: str, target: Path) -> None:
    """Download parallel byte ranges from the pinned SmolLM revision."""
    length = 364564558
    chunk = 8 * 1024 * 1024
    checksum = "cb7375a212a6583cbd96eaa739142f3a1a0d17cbd51043c60f081ea5ce6d21e3"
    with target.open("wb") as out:
        out.truncate(length)
    with httpx.Client(follow_redirects=True, timeout=30) as client:

        def write(start: int) -> None:
            end = min(start + chunk, length) - 1
            for attempt in range(3):
                try:
                    with client.stream(
                        "GET", url, headers={"Range": f"bytes={start}-{end}"}
                    ) as response:
                        if (
                            response.status_code != 206
                            or response.headers.get("Content-Range")
                            != f"bytes {start}-{end}/{length}"
                        ):
                            raise ValueError("Missing model range")
                        with target.open("r+b") as out:
                            out.seek(start)
                            for piece in response.iter_bytes(256 * 1024):
                                out.write(piece)
                    return
                except (httpx.HTTPError, ValueError):
                    if attempt == 2:
                        raise

        with ThreadPoolExecutor(max_workers=6) as pool:
            list(pool.map(write, range(0, length, chunk)))
    with target.open("rb") as data:
        if hashlib.file_digest(data, "sha256").hexdigest() != checksum:
            raise ValueError("Invalid model checksum")


def weights(repo: str, revision: str, model: str) -> Path:
    root = Path(tempfile.gettempdir()) / "documind-weights" / revision
    with lock:
        for name in ("tokenizer.json", model):
            target = root / name
            if target.exists():
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            temp = target.with_suffix(".downloading")
            url = f"https://huggingface.co/{repo}/resolve/{revision}/{name}"
            try:
                if name == "onnx/model_int8.onnx":
                    decoder(url, temp)
                    temp.replace(target)
                    continue
                with httpx.stream(
                    "GET", url, timeout=45, follow_redirects=True
                ) as response:
                    response.raise_for_status()
                    with temp.open("wb") as stream:
                        for piece in response.iter_bytes(1024 * 512):
                            stream.write(piece)
                if temp.stat().st_size < 100000:
                    raise ValueError("Incomplete model file")
                temp.replace(target)
            finally:
                temp.unlink(missing_ok=True)
    return root
