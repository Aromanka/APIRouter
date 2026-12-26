"""Build a source archive from explicit deployment inputs, excluding runtime state."""

from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parent
FILES = (
    "README.md",
    "requirements.txt",
    "requirements-dev.txt",
    "pyproject.toml",
    ".gitignore",
    ".gitattributes",
    "build_release.py",
    "test_openai_key.py",
    "deploy/apirouter.service",
    "deploy/stage2.sh",
    "deploy/nginx.conf",
    "deploy/nginx-http.conf",
    ".env.example",
    "tests/call_router.py",
    "config/config.example.yaml",
    "config/users.example.yaml",
    "config/local.example.yaml",
)
PATTERNS = (
    "docs/*.md",
    "src/apirouter/**/*.py",
    "src/apirouter/db/migrations/*.sql",
    "tests/test_*.py",
    "tests/conftest.py",
    "tests/bench_local.py",
    "tests/bench_sse.py",
)


def build():
    output = ROOT / "dist" / "APIRouter-stage2.zip"
    output.parent.mkdir(exist_ok=True)
    files = {ROOT / path for path in FILES}
    for pattern in PATTERNS:
        files.update(ROOT.glob(pattern))
    with ZipFile(output, "w", compression=ZIP_DEFLATED) as archive:
        for path in sorted(files):
            if path.is_symlink() or not path.resolve().is_relative_to(ROOT):
                raise ValueError("Untrusted archive input")
            archive.writestr(
                path.relative_to(ROOT).as_posix(), path.read_bytes().replace(b"\r\n", b"\n")
            )
    with ZipFile(output) as archive:
        if (
            archive.testzip()
            or "src/apirouter/db/migrations/001_initial.sql" not in archive.namelist()
        ):
            raise ValueError("Archive verification failed")
    print(output)


if __name__ == "__main__":
    build()
