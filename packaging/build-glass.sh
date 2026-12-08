#!/bin/sh
# Build the Liquid Glass interface (mac/Glass.swift) into the library relecture/native.py loads.
# Needs macOS 26 or later at run time; on older systems the app keeps the web interface only.
set -e
cd "$(dirname "$0")/.."
mkdir -p relecture/native
swiftc -O -swift-version 5 -parse-as-library -emit-library \
  -target arm64-apple-macos26.0 \
  -module-name RelectureGlass \
  -o relecture/native/libRelectureGlass.dylib \
  mac/Glass.swift
