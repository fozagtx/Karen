#!/usr/bin/env bash
# Rebuild src/karen/static/app.css after changing classes. Needed only for development: app.css is committed.
set -euo pipefail
static="$(cd "$(dirname "$0")/../src/karen/static" && pwd)"
work="$(mktemp -d)"; trap 'rm -rf "$work"' EXIT
cp "$static"/{app.src.css,index.html,app.js} "$work"
cd "$work" && npm init -y >/dev/null && npm install --silent tailwindcss@4 @tailwindcss/cli@4
npx @tailwindcss/cli -i app.src.css -o "$static/app.css" --minify
