# PyInstaller spec for the client edition's onedir build (design §14, C4). Built by build.py.
# Flags proven in the C0 spike: collect banyan whole, and copy the package metadata pydantic-ai
# reads at import (it fails with PackageNotFoundError otherwise).
from PyInstaller.utils.hooks import collect_all, collect_submodules, copy_metadata

datas, binaries, hiddenimports = [], [], []
for package in ("banyan", "lite_aicli"):
    d, b, h = collect_all(package)
    datas += d
    binaries += b
    hiddenimports += h
datas += copy_metadata("banyan") + copy_metadata("genai_prices")
datas += copy_metadata("pydantic-ai-slim", recursive=True)
for package in ("uvicorn", "pydantic_ai", "aiosqlite", "claude_agent_sdk"):
    hiddenimports += collect_submodules(package)

# Not shipped: claude-agent-sdk's own copy of Claude Code. The learner installs and signs in to
# Claude Code themselves; lite-aicli then finds it on PATH (owner 2026-12-01).
def _not_bundled_claude(entries):
    return [e for e in entries if "claude_agent_sdk/_bundled" not in e[0].replace("\\", "/")]

a = Analysis(["entry.py"], datas=datas, binaries=binaries, hiddenimports=hiddenimports)
a.datas = _not_bundled_claude(a.datas)
a.binaries = _not_bundled_claude(a.binaries)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="banyan", console=True)
coll = COLLECT(exe, a.binaries, a.datas, name="banyan")
