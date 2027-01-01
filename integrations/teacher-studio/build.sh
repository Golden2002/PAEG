#!/usr/bin/env bash
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
root="$(cd "$here/../.." && pwd)"
source_dir="${1:?Provide the repository of Golden2002/biology-teaching-studio}"
work="$(mktemp -d)"
trap 'rm -rf -- "$work"' EXIT
git -C "$source_dir" archive 391909cf6dd07f31dfb2c695b5a2fc6a918395a0 | tar xf - -C "$work"
cd "$work"
git apply "$here/bridge.patch"
npm ci --ignore-scripts --no-audit --no-fund
npm test
npm run build -- --base=/studio/
cp LICENSE THIRD-PARTY-NOTICES.txt dist/
mkdir -p "$root/05_实现原型/studio_web"
cp -R dist/. "$root/05_实现原型/studio_web/"
