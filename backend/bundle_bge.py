"""Vercel build step. Bundle the same pinned quantized BGE encoder as before."""

import hashlib
import shutil
from pathlib import Path
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parent / "app" / "bge"
REVISION = "ea104dacec62c0de699686887e3f920caeb4f3e3"
URL = f"https://huggingface.co/Xenova/bge-small-en-v1.5/resolve/{REVISION}"
FILES = {
    "tokenizer.json": "d241a60d5e8f04cc1b2b3e9ef7a4921b27bf526d9f6050ab90f9267a1f9e5c66",
    "onnx/model_quantized.onnx": "6c9c6101a956d62dfb5e7190c538226c0c5bb9cb27b651234b6df063ee7dbfe4",
}


def verified(path: Path, checksum: str) -> bool:
    if not path.is_file():
        return False
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest() == checksum


def bundle() -> None:
    for name, checksum in FILES.items():
        target = ROOT / name
        if verified(target, checksum):
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        with urlopen(f"{URL}/{name}", timeout=90) as response, target.open("wb") as out:
            shutil.copyfileobj(response, out)
        if not verified(target, checksum):
            raise RuntimeError(f"Invalid BGE artifact {name}")


if __name__ == "__main__":
    bundle()
