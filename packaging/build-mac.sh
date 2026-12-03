#!/bin/sh
# Build Relecture.app and Relecture.dmg for Apple Silicon Macs into dist/.
set -e
cd "$(dirname "$0")/.."
VERSION=$(uv run python -c "import tomllib;print(tomllib.load(open('pyproject.toml','rb'))['project']['version'])")

uv run pyinstaller --noconfirm --clean --windowed \
  --name Relecture \
  --osx-bundle-identifier io.github.eagle233fake.relecture \
  --target-architecture arm64 \
  --add-data relecture/web:relecture/web \
  --collect-all mlx \
  --collect-all mlx_whisper \
  --collect-data imageio_ffmpeg \
  --collect-binaries imageio_ffmpeg \
  --collect-submodules webview \
  --collect-submodules uvicorn \
  --hidden-import keyring.backends.macOS \
  --hidden-import tiktoken_ext.openai_public \
  --exclude-module playwright \
  --exclude-module torch \
  --exclude-module mlx_whisper.torch_whisper \
  packaging/launcher.py

# Version shown in Finder's Get Info.
/usr/libexec/PlistBuddy -c "Set :CFBundleShortVersionString $VERSION" dist/Relecture.app/Contents/Info.plist
/usr/libexec/PlistBuddy -c "Add :LSMinimumSystemVersion string 13.5" dist/Relecture.app/Contents/Info.plist 2>/dev/null || true

# Ad-hoc signature: required on Apple Silicon. Not notarized, so the first launch needs
# right-click > Open (see README).
codesign --force --deep --sign - dist/Relecture.app

rm -f "dist/Relecture-$VERSION.dmg"
STAGE=$(mktemp -d)
cp -R dist/Relecture.app "$STAGE/"
ln -s /Applications "$STAGE/Applications"
hdiutil create -volname Relecture -srcfolder "$STAGE" -ov -format UDZO "dist/Relecture-$VERSION.dmg" >/dev/null
rm -rf "$STAGE"
echo "dist/Relecture-$VERSION.dmg"
