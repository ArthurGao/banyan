"""Build the client edition's zip for this platform (design §14, C4).

    cd backend && uv run --no-sync --group packaging python ../packaging/build.py

Builds the frontend into the package (backend/src/banyan/web), runs PyInstaller with banyan.spec
and writes packaging/dist/banyan-<version>-<os>-<arch>.zip (top-level folder `banyan/`).
"""

import importlib.metadata
import platform
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
WEB = ROOT / "backend" / "src" / "banyan" / "web"
BUILD, DIST = HERE / "build", HERE / "dist"


def target() -> str:
    system = {"darwin": "macos", "win32": "windows"}.get(sys.platform, "linux")
    arch = {"arm64": "arm64", "aarch64": "arm64"}.get(platform.machine().lower(), "x64")
    return f"{system}-{arch}"


def main() -> Path:
    shutil.rmtree(WEB, ignore_errors=True)
    pnpm = shutil.which("pnpm")  # finds pnpm.cmd on Windows, no shell needed
    if pnpm is None:
        sys.exit("pnpm is not on PATH")
    subprocess.run([pnpm, "--dir", str(ROOT / "frontend"), "build"], check=True)
    shutil.copytree(ROOT / "frontend" / "dist", WEB)
    shutil.rmtree(BUILD, ignore_errors=True)
    subprocess.run(
        [sys.executable, "-m", "PyInstaller", "--noconfirm", "--distpath", str(BUILD / "dist"),
         "--workpath", str(BUILD / "work"), str(HERE / "banyan.spec")],
        check=True, cwd=HERE,
    )  # fmt: skip
    DIST.mkdir(exist_ok=True)
    name = f"banyan-{importlib.metadata.version('banyan')}-{target()}"
    archive = Path(shutil.make_archive(str(DIST / name), "zip", BUILD / "dist", "banyan"))
    print(f"{archive} {archive.stat().st_size / 1e6:.0f} MB")
    return archive


if __name__ == "__main__":
    main()
