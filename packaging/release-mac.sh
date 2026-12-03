#!/bin/sh
# Build the app, publish the zip as a release on the Homebrew tap, and point the cask at it.
# Needs the personal GitHub login in ~/.config/gh-personal and the tap checked out at
# ../homebrew-tap (override with TAP_DIR).
set -e
cd "$(dirname "$0")/.."
TAP_DIR=${TAP_DIR:-../homebrew-tap}
export GH_CONFIG_DIR="$HOME/.config/gh-personal"
VERSION=$(uv run python -c "import tomllib;print(tomllib.load(open('pyproject.toml','rb'))['project']['version'])")
ZIP="dist/Relecture-$VERSION.zip"

./packaging/build-mac.sh
SHA=$(shasum -a 256 "$ZIP" | cut -d' ' -f1)

gh release create "relecture-v$VERSION" "$ZIP" --repo Eagle233Fake/homebrew-tap \
  --title "Relecture $VERSION" --notes "${NOTES:-Relecture $VERSION}"

cd "$TAP_DIR"
git pull -q
sed -i '' -e "s/^  version \".*\"/  version \"$VERSION\"/" -e "s/^  sha256 \".*\"/  sha256 \"$SHA\"/" Casks/relecture.rb
git commit -qam "relecture $VERSION"
git push -q
echo "released $VERSION ($SHA)"
