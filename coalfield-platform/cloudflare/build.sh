#!/usr/bin/env bash
# Build the serverless bundle for Cloudflare Pages.
#
#   ./cloudflare/build.sh
#   npx wrangler pages deploy cloudflare/dist --project-name minewatch
#
# Deployment needs YOUR Cloudflare account. Run `npx wrangler login` once
# first — it opens a browser for OAuth. No token is stored in this repo and
# none should be.

set -euo pipefail
cd "$(dirname "$0")/.."

echo "==> regenerating seed"
python data/generate_seed.py >/dev/null
python data/validate_seed.py

echo "==> running change detection over the seeded pits"
python data/detect_change.py

echo "==> exporting the API as static JSON"
python data/export_static.py --out cloudflare/dist

echo "==> building the frontend in serverless mode"
# Into dist-static, NOT dist. web/dist is what preview_server.py serves on
# port 8000, and writing the serverless bundle there silently replaced the
# live frontend with one that asks for /api/v1/*.json - paths the live API
# does not answer. The page then showed no data and the API looked broken
# when it was not.
cd web
VITE_STATIC_API=1 npm run build -- --outDir dist-static --emptyOutDir
cd ..

echo "==> assembling"
# Vite emits content-hashed filenames, so a plain copy leaves every previous
# build's assets behind and the bundle grows without bound. Clear them first.
rm -rf cloudflare/dist/assets
cp -r web/dist-static/* cloudflare/dist/

# The frontend build wipes nothing outside assets/, but be explicit: these two
# are hand-written and must survive every rebuild.
test -f cloudflare/dist/_headers   || { echo "missing _headers"; exit 1; }
test -f cloudflare/dist/_redirects || { echo "missing _redirects"; exit 1; }

FILES=$(find cloudflare/dist -type f | wc -l)
SIZE=$(du -sh cloudflare/dist | cut -f1)
echo
echo "ready: $FILES files, $SIZE  ->  cloudflare/dist"
echo "deploy: npx wrangler pages deploy cloudflare/dist --project-name minewatch"
