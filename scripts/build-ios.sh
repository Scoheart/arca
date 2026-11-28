#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/../apps/ios"
xcodegen generate --spec project.yml
xcodebuild -project ArcaIOS.xcodeproj -scheme ArcaIOS -configuration Debug \
  -destination 'generic/platform=iOS Simulator' -derivedDataPath DerivedData \
  CODE_SIGNING_ALLOWED=NO "$@" build
