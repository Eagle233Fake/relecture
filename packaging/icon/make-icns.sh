#!/bin/sh
# Render icon.svg into Relecture.icns. Run after changing the SVG; the build uses the .icns.
set -e
cd "$(dirname "$0")"
SET=$(mktemp -d)/Relecture.iconset
mkdir -p "$SET"
for s in 16 32 128 256 512; do
  swift render.swift icon.svg "$SET/icon_${s}x${s}.png" $s
  swift render.swift icon.svg "$SET/icon_${s}x${s}@2x.png" $((s * 2))
done
iconutil -c icns "$SET" -o Relecture.icns
