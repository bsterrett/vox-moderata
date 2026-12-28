"""Build the cloud queue worker's code package: a Lambda zip for Python 3.12 on arm64 Linux.

Dependencies are the `worker` group in pyproject.toml, at the versions and hashes in
uv.lock, downloaded as ready-made Linux wheels, so the package can be built on
Windows. The project's own modules are listed by name: anything that needs Docling,
Playwright, RapidOCR, or Windows speech stays out, and a test checks that the
worker imports without them.
"""

from __future__ import annotations

import hashlib
import io
import subprocess
import zipfile
from pathlib import Path

PACKAGE_DIR = Path(__file__).parents[1]
PROJECT_DIR = PACKAGE_DIR.parents[1]
MODULES = (
    "__init__.py",
    "bedrock_model.py",
    "capture.py",
    "html_ingest.py",
    "models.py",
    "narration.py",
    "network_guard.py",
    "ocr_layout.py",
    "player.py",
    "policy_writer.py",
    "polly.py",
    "polly_document.py",
    "prepare_document.py",
    "processing_queue.py",
    "report.py",
    "section_tracks.py",
    "segment.py",
    "spend_ledger.py",
    "web_extract.py",
    "hosting/__init__.py",
    "hosting/api.py",
    "hosting/bundle.py",
    "hosting/queue_worker.py",
    "web/navigation.js",
    "web/player.css",
    "web/player.html",
    "web/player.js",
)
PLATFORM = "aarch64-manylinux_2_28"  # Lambda's Python 3.12 runs on Amazon Linux 2023
PYTHON_VERSION = "3.12"
UNZIPPED_LIMIT = 250 * 1024 * 1024  # Lambda's limit for a zip package
# Files that differ between builds, or that nothing at run time needs.
SKIPPED_NAMES = {"RECORD", "INSTALLER", "REQUESTED", "direct_url.json", "uv_cache.json", ".lock"}


def _run(command: list[str]) -> str:
    completed = subprocess.run(command, cwd=PROJECT_DIR, capture_output=True, text=True, encoding="utf-8")
    if completed.returncode != 0:
        raise RuntimeError(f"{' '.join(command[:3])} failed: {completed.stderr.strip()[-600:]}")
    return completed.stdout


def install_dependencies(target: Path, *, platform: str = PLATFORM) -> None:
    """Unpack the locked dependencies' Linux wheels into ``target``; nothing is built or run."""
    target.mkdir(parents=True, exist_ok=True)
    requirements = target.parent / f"{target.name}-requirements.txt"
    requirements.write_text(_run(["uv", "export", "--frozen", "--only-group", "worker", "--no-emit-project",
                                  "--no-header", "--quiet"]), encoding="utf-8")
    _run(["uv", "pip", "install", "--quiet", "--target", str(target.resolve()), "--python-platform", platform,
          "--python-version", PYTHON_VERSION, "--only-binary", ":all:", "--require-hashes", "--no-deps",
          "--requirements", str(requirements.resolve())])


def project_files() -> dict[str, bytes]:
    return {f"dense_reader/{name}": (PACKAGE_DIR / name).read_bytes().replace(b"\r\n", b"\n") for name in MODULES}


def dependency_files(target: Path) -> dict[str, bytes]:
    return {
        path.relative_to(target).as_posix(): path.read_bytes()
        for path in sorted(target.rglob("*"))
        if path.is_file() and path.name not in SKIPPED_NAMES and "__pycache__" not in path.parts
        and path.relative_to(target).parts[0] != "bin"
    }


def zip_files(files: dict[str, bytes]) -> bytes:
    """A zip whose bytes depend only on the files' names and contents."""
    size = sum(len(data) for data in files.values())
    if size > UNZIPPED_LIMIT:
        raise RuntimeError(f"The worker package unpacks to {size / 1024 / 1024:.0f} MB, above Lambda's 250 MB limit")
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name in sorted(files):
            info = zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.create_system = 3  # Unix, so the permissions below apply wherever this is built
            info.external_attr = 0o644 << 16
            archive.writestr(info, files[name])
    return buffer.getvalue()


def worker_package(build_dir: Path) -> tuple[str, bytes]:
    """The worker's zip and its S3 key under releases/. ``build_dir`` must be empty or absent."""
    if build_dir.exists() and any(build_dir.iterdir()):
        raise RuntimeError(f"{build_dir} is not empty")
    dependencies = build_dir / "dependencies"
    install_dependencies(dependencies)
    data = zip_files({**dependency_files(dependencies), **project_files()})
    return f"releases/worker-{hashlib.sha256(data).hexdigest()[:16]}.zip", data
