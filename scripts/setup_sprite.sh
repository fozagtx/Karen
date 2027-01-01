#!/usr/bin/env bash
# Install or update Karen. Run this inside the Sprite, from the repository. Safe to run again.
# Usage: scripts/setup_sprite.sh <your language model connector, as sprite-env knows it>
set -euo pipefail
cd "$(dirname "$0")/.."
home="$PWD"

ZEROCLAW_VERSION=v0.9.1
case "$(uname -m)" in
  x86_64)  target=x86_64-unknown-linux-gnu;  sum=970e2fe0f2edb7d3fe5bb76b23540e37e69f13fd20f910996003ad3615b1d6e8 ;;
  aarch64) target=aarch64-unknown-linux-gnu; sum=fa5803aacaf0ff65ff68fe1a1940ffaedd5e9065fae0a38b99e90a2ab46a0e26 ;;
  *) echo "ZeroClaw has no build for $(uname -m)"; exit 1 ;;
esac

echo "1/4  ZeroClaw $ZEROCLAW_VERSION"
if ! bin/zeroclaw --version 2>/dev/null | grep -q "${ZEROCLAW_VERSION#v}"; then
  work="$(mktemp -d)"; trap 'rm -rf "$work"' EXIT
  curl -fsSL -o "$work/zeroclaw.tgz" \
    "https://github.com/zeroclaw-labs/zeroclaw/releases/download/$ZEROCLAW_VERSION/zeroclaw-$target.tar.gz"
  echo "$sum  $work/zeroclaw.tgz" | sha256sum -c --quiet
  mkdir -p bin && tar -xzf "$work/zeroclaw.tgz" -C bin zeroclaw
fi

echo "2/4  Python packages"
if command -v uv >/dev/null; then uv venv -q --allow-existing .venv && uv pip install -q --python .venv/bin/python -e .
else python3 -m venv .venv && .venv/bin/pip install -q -e .; fi

echo "3/4  Connectors"
[ -f karen.toml ] || cp karen.example.toml karen.toml
# Fill in any connector address that is still empty with the one the Sprite reports.
fill() {
  local field="$1" name url; shift
  grep -q "^$field = \"\"" karen.toml || return 0
  for name in "$@"; do
    url="$(sprite-env connectors find "$name" 2>/dev/null | grep -oE 'https?://[^"[:space:]]+/v1/gateway/[^/"[:space:]]+/[^/"[:space:]]+' | head -1 || true)"
    if [ -n "$url" ]; then sed -i "s|^$field = \"\"|$field = \"$url\"|" karen.toml; echo "     $field: $url"; return 0; fi
  done
  echo "     $field: not found. Add the connector in Fly's dashboard, allow this Sprite, and run this again."
}
if command -v sprite-env >/dev/null; then
  fill box box
  fill pinecone pinecone
  fill deepgram deepgram api.deepgram.com
  if [ -n "${1:-}" ]; then fill llm "$1"
  elif grep -q '^llm = ""' karen.toml; then echo "     llm: run this again with your model connector's name, or fill it in by hand"; fi
  .venv/bin/python -m karen.preflight || echo "     Fix the lines marked FAIL, then run this again."
else
  echo "     sprite-env is not here, so this is not a Sprite. Fill in karen.toml by hand."
fi

echo "4/4  Service"
if command -v sprite-env >/dev/null; then
  if sprite-env services get karen >/dev/null 2>&1; then sprite-env services restart karen
  else sprite-env services create karen --cmd "$home/.venv/bin/python" --args "-m,karen.main" --dir "$home" --http-port 8080; fi
  echo "Done. Run 'sprite url' on your own computer to get the address."
else
  echo "Start it with: .venv/bin/python -m karen.main"
fi
