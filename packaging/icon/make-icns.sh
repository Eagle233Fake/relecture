#!/bin/sh
# Render the icon SVGs. Run after changing one; the build and the app use the rendered files.
#   Relecture.icns          the app bundle's icon (the macOS style)
#   relecture/web/icons/    one PNG per style, for the Dock and the picker in settings
set -e
cd "$(dirname "$0")"
OUT=../../relecture/web/icons
mkdir -p "$OUT"
swift render.swift 512 macos.svg "$OUT/macos.png" fluent.svg "$OUT/fluent.png" \
  m1.svg "$OUT/m1.png" m2.svg "$OUT/m2.png" m3.svg "$OUT/m3.png"
SET=$(mktemp -d)/Relecture.iconset
mkdir -p "$SET"
for s in 16 32 128 256 512; do
  swift render.swift $s macos.svg "$SET/icon_${s}x${s}.png"
  swift render.swift $((s * 2)) macos.svg "$SET/icon_${s}x${s}@2x.png"
done
iconutil -c icns "$SET" -o Relecture.icns
