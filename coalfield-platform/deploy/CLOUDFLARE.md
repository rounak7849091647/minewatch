# Putting MineWatch on the internet with Cloudflare

## Which Cloudflare product, and why it matters

Cloudflare sells several things that all sound like hosting. Only one of them
runs this application without rewriting it.

| | Runs the Python API? | Verdict |
|---|---|---|
| **Tunnel (`cloudflared`)** | **Yes, unchanged** | Use this |
| Pages | No — static files only | Frontend renders, all 81 endpoints 404 |
| Workers / Pages Functions | No | See below |
| R2 | n/a — object storage | Useful addition for the orthophotos |
| Access (Zero Trust) | n/a — an auth gate | Use it, see "Authentication" |

**Why not Workers.** Cloudflare's Python Workers run on Pyodide with a fixed
package allowlist that does not include Shapely, inside a 128 MB memory limit
and a CPU-time cap. `data/preview_server.py` is a `ThreadingHTTPServer` and
would have to be rewritten as a `fetch` handler. The orthophotos are 30–220 MB
each and cannot live in a Worker bundle. The rewrite is real work with real
behaviour changes, which is the opposite of what a deployment should be.

**What Tunnel actually does.** `cloudflared` opens an outbound connection from
this machine to Cloudflare's edge. Cloudflare terminates TLS at a public
hostname and forwards requests down that connection to `localhost:8000`. Your
Python process serves them exactly as it does now.

Consequences worth being clear about:

- **No inbound firewall rule is needed** — the connection is outbound. Whatever
  you did for LAN access is irrelevant here.
- **No port forwarding, no public IP, no router configuration.**
- **The machine must be running.** Cloudflare provides the address, the
  certificate and the protection; it does not host the Python. Close the laptop
  and the site is down. That is the entire trade.

## Why the app is already ready for this

Three things that usually break behind a proxy, checked:

- **No mixed content.** Every tile host the map contacts is HTTPS. The only
  `http://` strings in the bundle are XML namespace identifiers, which are
  names, not fetches.
- **No absolute API URLs.** `web/src/api.js` uses `const BASE = '/api/v1'`, so
  the frontend calls whatever host it was served from.
- **The server reads its own hostname from the `Host` header**
  (`preview_server.py`). The OGC `/collections` and STAC catalogue links are
  built from it, so self-links come out as the public hostname automatically
  rather than pointing at `localhost` — which is the classic way a catalogue
  works locally and is useless once published.

## Quick tunnel — one command, no account

Good for showing somebody the thing this afternoon.

```bash
winget install --id Cloudflare.cloudflared
```

Then, with the server already running:

```bash
cloudflared tunnel --url http://localhost:8000
```

It prints a `https://<random-words>.trycloudflare.com` URL. That is the site.

The URL is random, changes every restart, and Cloudflare rate-limits it. There
is no account, no DNS and no configuration.

## Named tunnel — a stable address on your own domain

Needs a domain whose nameservers point at Cloudflare.

```bash
cloudflared tunnel login
cloudflared tunnel create minewatch
cloudflared tunnel route dns minewatch minewatch.example.gov.in
```

Then `~/.cloudflared/config.yml`:

```yaml
tunnel: minewatch
credentials-file: C:\Users\<you>\.cloudflared\<tunnel-id>.json

ingress:
  - hostname: minewatch.example.gov.in
    service: http://localhost:8000
    originRequest:
      # Orthophotos are read by HTTP range request, a few hundred kilobytes at
      # a time, and a large one can take a while to stream. The default 30s is
      # tight for a 220 MB COG over a domestic uplink.
      connectTimeout: 30s
      # Keep the origin connection open; the map opens many small ranged reads
      # in quick succession and reconnecting for each one is wasteful.
      keepAliveConnections: 8
  - service: http_status:404
```

Run it:

```bash
cloudflared tunnel run minewatch
```

Install it as a Windows service so it survives a reboot:

```bash
cloudflared service install
```

## Authentication — do this before sharing the URL

The platform has **no login**. Published as-is, anyone with the link can read
every lease, every finding, and use the show-cause notice generator. That is
fine on a LAN for a demonstration and not fine on a public hostname.

Cloudflare Access puts an identity gate in front of the tunnel, free for up to
50 users, without a line of application code:

1. Zero Trust dashboard → **Access → Applications → Add an application**
2. Self-hosted, domain `minewatch.example.gov.in`
3. Policy: **Allow**, include **Emails ending in** `@yourdepartment.gov.in`,
   or list individual addresses
4. Identity provider: one-time PIN by email needs no setup

Visitors then get an email-code prompt before the map loads. Note this also
gates `/api/v1/*`, which is what you want.

## Moving the orthophotos to R2

Optional, and worth it if the imagery is being viewed from outside your
network. 306 MB of COGs streaming out of a laptop uplink is the slow part.

R2 gives 10 GB free with **no egress charges**, and a COG is read by range
request, so a bucket is a better origin than a home connection.

1. Create a bucket, upload the `.tif` files from `data/imagery/`
2. Enable public access, or attach a custom domain
3. Set CORS on the bucket so the browser may read it cross-origin:

```json
[{ "AllowedOrigins": ["https://minewatch.example.gov.in"],
   "AllowedMethods": ["GET", "HEAD"],
   "AllowedHeaders": ["range"],
   "ExposeHeaders": ["content-range", "content-length", "accept-ranges"] }]
```

`ExposeHeaders` is the part people miss. Without `content-range` visible to
JavaScript, `geotiff.js` cannot tell what it received and the layer fails with
no useful error.

4. Point the manifest at the bucket — add a `url` to any entry in
   `data/imagery/manifest.json`:

```json
{
  "file": "karenkapura_rajasthan_cog.tif",
  "url": "https://imagery.example.gov.in/karenkapura_rajasthan_cog.tif",
  "...": "everything else unchanged"
}
```

Both backends prefer an explicit `url` over the local path and mark the entry
`remote: true`. Nothing else changes: the map reads the COG by range request
either way.

## What Cloudflare gives you beyond the URL

- **TLS**, issued and renewed automatically
- **DDoS protection** and a WAF in front of a home connection
- **Caching** of the static bundle at the edge
- **Your origin IP is never exposed** — there is no inbound path to the machine

## Checking it worked

Test the public hostname the way a browser does, not with a special header:

```bash
curl -sSI https://minewatch.example.gov.in/api/v1/health
curl -sS https://minewatch.example.gov.in/api/v1/imagery/local | head -c 400
```

Then open it in a browser on mobile data — not on the same Wi-Fi — which is the
only way to prove you are reaching it through Cloudflare rather than locally.

Range requests carry the imagery, so confirm they survive the hop:

```bash
curl -sSI -H "Range: bytes=0-1023" https://minewatch.example.gov.in/imagery/sadanand_cog.tif
```

A `206 Partial Content` with a `Content-Range` header means the orthophotos
will draw. A `200` with the whole file means something upstream is collapsing
ranges, and the map will appear to hang while it downloads hundreds of
megabytes.
