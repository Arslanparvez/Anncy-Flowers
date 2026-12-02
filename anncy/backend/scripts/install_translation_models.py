"""Install the two free offline company-name translation models once.

Run from backend: python scripts/install_translation_models.py
Models come from the official Argos Translate model index. No company names are
sent to a service. Model archives and licenses remain in the ignored model folder.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path, PurePosixPath
import shutil
import sys
from zipfile import ZipFile

import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.config import settings

MODELS = {
    "en_ar": "https://argos-net.com/v1/translate-en_ar-1_0.argosmodel",
    "ar_en": "https://argos-net.com/v1/translate-ar_en-1_0.argosmodel",
}


def install(pair, url, root):
    target = (root / pair).resolve()
    if (target / "model" / "model.bin").is_file() and (target / "sentencepiece.model").is_file():
        print(f"{pair}: already installed", flush=True)
        return
    root.mkdir(parents=True, exist_ok=True)
    archive = root / f"{pair}.argosmodel"
    if not archive.is_file():
        partial = root / f"{pair}.download"
        size, digest = 0, hashlib.sha256()
        with requests.get(url, stream=True, timeout=(15, 60)) as response:
            response.raise_for_status()
            with partial.open("wb") as handle:
                for chunk in response.iter_content(1024 * 1024):
                    if not chunk:
                        continue
                    size += len(chunk)
                    if size > 200 * 1024 * 1024:
                        raise ValueError("Model download exceeds its expected size")
                    handle.write(chunk)
                    digest.update(chunk)
                    if size % (20 * 1024 * 1024) == 0:
                        print(f"{pair}: downloaded {size // (1024 * 1024)} MB", flush=True)
        partial.replace(archive)
        print(f"{pair}: archive SHA256 {digest.hexdigest()}", flush=True)
    target.mkdir(parents=True, exist_ok=True)
    with ZipFile(archive) as package:
        metadata = [entry for entry in package.infolist() if PurePosixPath(entry.filename).name == "metadata.json"]
        if len(metadata) != 1:
            raise ValueError("Expected one model metadata file")
        model_prefix = PurePosixPath(metadata[0].filename).parent
        description = json.loads(package.read(metadata[0]))
        if f'{description["from_code"]}_{description["to_code"]}' != pair:
            raise ValueError("Model languages do not match the requested pair")
        if sum(entry.file_size for entry in package.infolist()) > 400 * 1024 * 1024:
            raise ValueError("Model archive exceeds the extraction limit")
        for entry in package.infolist():
            name = PurePosixPath(entry.filename)
            if entry.is_dir() or not name.is_relative_to(model_prefix):
                continue
            relative = name.relative_to(model_prefix)
            destination = (target / str(relative)).resolve()
            if not destination.is_relative_to(target) or ":" in str(relative) or name.is_absolute():
                raise ValueError("Unsafe path in translation model archive")
            destination.parent.mkdir(parents=True, exist_ok=True)
            with package.open(entry) as source, destination.open("wb") as output:
                shutil.copyfileobj(source, output)
    (target / "SOURCE.txt").write_text(f"Source: {url}\nOfficial model index: https://github.com/argosopentech/argospm-index\n", encoding="utf-8")
    if not (target / "model" / "model.bin").is_file() or not (target / "sentencepiece.model").is_file():
        raise ValueError("The model package is incomplete")
    print(f"{pair}: installed in {target}", flush=True)


if __name__ == "__main__":
    root = settings.translation_models_dir.resolve()
    for pair, url in MODELS.items():
        install(pair, url, root)
