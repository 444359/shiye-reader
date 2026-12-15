#!/bin/bash
# Ad-hoc sign 拾页.app on macOS (no Apple Developer certificate required).
# Full Gatekeeper-free distribution still needs Developer ID + notarization.
# Usage: bash packaging/macos/sign_app.sh "/path/to/拾页.app"
set -e
APP="${1:-拾页.app}"
if [ ! -d "$APP" ]; then
  echo "app bundle not found: $APP" >&2
  exit 1
fi
codesign --force --deep --sign - "$APP"
codesign --verify --deep --strict --verbose=2 "$APP"
echo "ad-hoc signed: $APP"
