#!/usr/bin/env bash
# Build the Windows x64 NSIS installer on Linux.
#
# The backend is not frozen: it ships as the official Windows embeddable Python, the backend's
# win_amd64 wheels (installed cross-platform by uv) and the app source, next to a bundled
# ffmpeg.exe/ffprobe.exe and the WhisperX alignment model. electron-builder packs these as extraResources and builds the NSIS
# installer; Wine runs rcedit (exe icon and version info) and the NSIS uninstaller stub.
#
# Output: frontend/dist/domono-incident-reports-<version>-setup.exe
# Usage:  scripts/build-win.sh [--stage-only]   (--stage-only: stop after staging build/win)
# Needs: curl, unzip, sha256sum, uv, npm, wine with 32-bit support (wine32:i386). Downloads are cached in build/cache.
set -euo pipefail

ROOT=$(cd "$(dirname "$0")/.." && pwd)
CACHE="$ROOT/build/cache"
STAGE="$ROOT/build/win" # python/, backend/, ffmpeg/, models/ -> resources/ in the installed app

# Last CPython 3.12 release with Windows binaries; must match backend/pyproject.toml.
PY_VERSION=3.12.10
PY_URL="https://www.python.org/ftp/python/$PY_VERSION/python-$PY_VERSION-embed-amd64.zip"
PY_SHA256=4acbed6dd1c744b0376e3b1cf57ce906f9dc9e95e68824584c8099a63025a3c3

# Gyan.dev "essentials" static build (GPL; includes libmp3lame). Versioned, immutable URL.
FFMPEG_VERSION=7.1.1
FFMPEG_URL="https://github.com/GyanD/codexffmpeg/releases/download/$FFMPEG_VERSION/ffmpeg-$FFMPEG_VERSION-essentials_build.zip"
FFMPEG_SHA256=04861d3339c5ebe38b56c19a15cf2c0cc97f5de4fa8910e4d47e5e6404e4a2d4

# WhisperX's English alignment model (torchaudio WAV2VEC2_ASR_BASE_960H), loaded from
# resources/models (DOMONO_ALIGN_MODEL_DIR) so the installed app never downloads it.
ALIGN_MODEL_FILE=wav2vec2_fairseq_base_ls960_asr_ls960.pth
ALIGN_MODEL_URL="https://download.pytorch.org/torchaudio/models/$ALIGN_MODEL_FILE"
ALIGN_MODEL_SHA256=488fd4f16de84438ffc945334278c1b9fb9b7159a806c1080b16111a958c945d
# NLTK's sentence splitter, which whisperx uses; only its English data is shipped.
PUNKT_URL="https://raw.githubusercontent.com/nltk/nltk_data/gh-pages/packages/tokenizers/punkt_tab.zip"
PUNKT_SHA256=e57f64187974277726a3417ca6f181ec5403676c717672eef6a748a7b20e0106

STAGE_ONLY=false
[[ ${1:-} == --stage-only ]] && STAGE_ONLY=true

step() { printf '\n==> %s\n' "$*"; }

for tool in curl unzip sha256sum uv npm wine; do
  command -v "$tool" >/dev/null || { echo "Missing required tool: $tool" >&2; exit 1; }
done

# fetch URL SHA256 -> prints the cached file path; re-downloads only if missing.
fetch() {
  local url=$1 sha=$2 file="$CACHE/${1##*/}"
  if [[ ! -f $file ]]; then
    curl -fL --retry 3 --progress-bar -o "$file.part" "$url" >&2
    mv "$file.part" "$file"
  fi
  if ! echo "$sha  $file" | sha256sum --check --status; then
    echo "Checksum mismatch for $file (expected $sha). Delete it to re-download." >&2
    exit 1
  fi
  echo "$file"
}

step "Checking the backend imports without dev dependencies"
# Catches code that imports a package only the test tools pull in (it would crash when installed).
uv run --directory "$ROOT/backend" --isolated --no-dev --quiet \
  python -c "import app.main, app.ai.openai_impl, app.ai.fake_impl, app.ai.whisperx_impl, whisperx.alignment"

mkdir -p "$CACHE"
rm -rf "$STAGE"
mkdir -p "$STAGE"

step "Embeddable Python $PY_VERSION"
unzip -q "$(fetch "$PY_URL" "$PY_SHA256")" -d "$STAGE/python"
# The ._pth file replaces sys.path entirely (the working directory is NOT added), so list the
# backend source explicitly. Paths are relative to python.exe's folder.
cat > "$STAGE/python/python312._pth" <<'EOF'
python312.zip
.
Lib\site-packages
..\backend
EOF

step "Backend dependencies (win_amd64 wheels)"
uv export --project "$ROOT/backend" --frozen --no-dev --no-hashes --no-emit-project \
  --quiet -o "$CACHE/requirements.txt"
uv pip install --quiet --no-deps --only-binary :all: \
  --python-platform x86_64-pc-windows-msvc --python-version 3.12 \
  --target "$STAGE/python/Lib/site-packages" -r "$CACHE/requirements.txt"
# torch ships ~0.9 GB of .lib files and C++ headers for compiling extensions against it; the
# app only loads its DLLs.
find "$STAGE/python/Lib/site-packages" -name '*.lib' -delete
rm -rf "$STAGE/python/Lib/site-packages/torch/include"

step "Backend source"
mkdir -p "$STAGE/backend"
cp -r "$ROOT/backend/app" "$STAGE/backend/"
find "$STAGE/backend" -name __pycache__ -type d -prune -exec rm -rf {} +

# Bytecode is portable across platforms for the same CPython minor version. Precompiling avoids
# recompiling on every start (an install under Program Files can't write __pycache__), and
# unchecked-hash .pyc files stay valid whatever timestamps the installer gives the sources.
step "Precompiling bytecode"
uv run --project "$ROOT/backend" --no-dev python -m compileall -q -j 0 \
  --invalidation-mode unchecked-hash "$STAGE/python/Lib/site-packages" "$STAGE/backend" >/dev/null

step "ffmpeg $FFMPEG_VERSION"
mkdir -p "$STAGE/ffmpeg"
FFMPEG_DIR="ffmpeg-$FFMPEG_VERSION-essentials_build"
unzip -q -j "$(fetch "$FFMPEG_URL" "$FFMPEG_SHA256")" \
  "$FFMPEG_DIR/bin/ffmpeg.exe" "$FFMPEG_DIR/bin/ffprobe.exe" "$FFMPEG_DIR/LICENSE" \
  -d "$STAGE/ffmpeg"

step "Alignment model"
mkdir -p "$STAGE/models/nltk_data/tokenizers"
cp "$(fetch "$ALIGN_MODEL_URL" "$ALIGN_MODEL_SHA256")" "$STAGE/models/$ALIGN_MODEL_FILE"
unzip -q "$(fetch "$PUNKT_URL" "$PUNKT_SHA256")" 'punkt_tab/english/*' -d "$STAGE/models/nltk_data/tokenizers"

if $STAGE_ONLY; then
  step "Staged in $STAGE"
  exit 0
fi

step "Electron app and NSIS installer"
# A dedicated prefix: the user's ~/.wine may be 64-bit only (created before wine32 was
# installed), and NSIS needs 32-bit support to generate the uninstaller.
export WINEPREFIX="$ROOT/build/wineprefix" WINEDEBUG=-all WINEDLLOVERRIDES="winemenubuilder.exe=d"
cd "$ROOT/frontend"
npm run build
npx electron-builder --win nsis --x64 --publish never

step "Done"
ls -lh "$ROOT"/frontend/dist/*-setup.exe
