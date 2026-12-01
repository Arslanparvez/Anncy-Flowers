"""Create a source handover archive from explicit source roots; excludes runtime data."""
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED
import hashlib

root = Path(__file__).resolve().parents[1]
paths = ["README.md", "docs", "deploy", "scripts", "backend/app", "backend/tests", "backend/requirements.txt",
         "backend/pytest.ini", "backend/.env.example", "frontend/src", "frontend/public", "frontend/scripts",
         "frontend/package.json", "frontend/package-lock.json", "frontend/angular.json", "frontend/tsconfig.json",
         "frontend/tsconfig.app.json", "firestore.rules", "firestore.indexes.json", "firebase.json", ".gitignore", ".dockerignore"]
destination = root / "releases"
destination.mkdir(exist_ok=True)
archive = destination / "anncy-mvp-source.zip"
files = set()
for name in paths:
    source = root / name
    for path in (source.rglob("*") if source.is_dir() else [source]):
        if path.is_file() and "__pycache__" not in path.parts and path.suffix != ".pyc":
            if path.name == ".env" or path.name.lower().endswith((".pem", ".key")) or path.name == "serviceAccount.json":
                raise SystemExit("Unexpected credential file found; archive aborted")
            files.add(path)
with ZipFile(archive, "w", ZIP_DEFLATED) as output:
    for path in sorted(files): output.write(path, path.relative_to(root).as_posix())
with archive.open("rb") as handle: checksum = hashlib.file_digest(handle, "sha256").hexdigest()
(destination / "anncy-mvp-source.sha256").write_text(checksum+"  anncy-mvp-source.zip\n", encoding="ascii")
print(f"Packaged {len(files)} source files; SHA-256 {checksum}")
