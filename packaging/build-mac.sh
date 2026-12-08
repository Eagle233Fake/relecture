#!/bin/sh
# Build Relecture.app and the zip the Homebrew cask downloads, into dist/ (Apple Silicon).
set -e
cd "$(dirname "$0")/.."
VERSION=$(uv run python -c "import tomllib;print(tomllib.load(open('pyproject.toml','rb'))['project']['version'])")

./packaging/build-glass.sh

uv run pyinstaller --noconfirm --clean --windowed \
  --name Relecture \
  --osx-bundle-identifier io.github.eagle233fake.relecture \
  --target-architecture arm64 \
  --icon packaging/icon/Relecture.icns \
  --add-data relecture/web:relecture/web \
  --add-binary relecture/native/libRelectureGlass.dylib:relecture/native \
  --collect-submodules webview \
  --collect-submodules uvicorn \
  --hidden-import keyring.backends.macOS \
  --exclude-module playwright \
  --exclude-module torch \
  packaging/launcher.py

# Version shown in Finder's Get Info.
/usr/libexec/PlistBuddy -c "Set :CFBundleShortVersionString $VERSION" dist/Relecture.app/Contents/Info.plist
/usr/libexec/PlistBuddy -c "Add :LSMinimumSystemVersion string 13.5" dist/Relecture.app/Contents/Info.plist 2>/dev/null || true

# Signed with our own certificate, the same every release, so macOS keeps treating each new
# version as the same app: the Keychain doesn't ask again for the saved API key after an
# upgrade. (Ad-hoc signing ties the app's identity to its exact code, so every build looked
# new.) The certificate is self-signed, not Apple's, so it isn't notarized: the first launch
# still needs the Homebrew cask to clear the quarantine flag.
# The certificate is "Relecture Signing" in the login keychain, SHA-1 below. Losing it means
# every user is asked once more; a backup is in ~/.relecture-signing.
SIGN_ID=${SIGN_ID:-3561CA1D452EF886908788DD0C16F46E1D171CB7}
if ! security find-identity -p codesigning | grep -q "$SIGN_ID"; then
  echo "The signing certificate $SIGN_ID is not in the keychain." >&2
  echo "Import ~/.relecture-signing/relecture-signing.p12 (password: Keychain item \"Relecture signing p12\")." >&2
  exit 1
fi
codesign --force --deep --sign "$SIGN_ID" dist/Relecture.app
codesign --verify --deep --strict dist/Relecture.app

# ditto keeps the bundle's symlinks and code signature intact; plain zip does not.
rm -f "dist/Relecture-$VERSION.zip"
ditto -c -k --keepParent dist/Relecture.app "dist/Relecture-$VERSION.zip"
shasum -a 256 "dist/Relecture-$VERSION.zip"
