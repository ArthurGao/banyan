# Building the client edition's zip

Design §14 (C4). One zip per platform, built on that platform (PyInstaller does not cross-compile).

```sh
cd frontend && pnpm install
cd ../backend && uv sync --group packaging
uv run --no-sync python ../packaging/build.py        # -> packaging/dist/banyan-<version>-<os>-<arch>.zip
uv run --no-sync python ../packaging/smoke.py ../packaging/dist/*.zip
```

- `build.py` builds the frontend into `backend/src/banyan/web` (ignored by git), runs PyInstaller with
  `banyan.spec` (onedir) and zips `banyan/`.
- `banyan.spec` leaves out claude-agent-sdk's own copy of Claude Code: learners install and sign in to
  Claude Code themselves (owner 2026-12-01), and lite-aicli finds it on PATH.
- `smoke.py` unzips into a folder whose path has spaces and checks `selfcheck`, `version`, a fake-model
  start, `/health`, `/v1/meta`, the page, a second start and Ctrl-C. CI runs both on macOS (arm64 and
  Intel), Windows and Linux (`.github/workflows/client-build.yml`); a `client-v*` tag publishes the
  zips as a GitHub Release.
