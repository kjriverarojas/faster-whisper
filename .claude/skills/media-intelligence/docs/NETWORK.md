# Network permissions

The cloud environment allows only listed hosts (plus package registries).
A blocked host shows up as `403 Forbidden (agent proxy: no rule or network
setting allows this host)`. media-intel reports it as a structured error with
`"code": "network_blocked"` and the host in `details.host`.

Rules for Claude: ask the user before any change, request exact hosts only,
and never route around the proxy or a site's limits (no fake browser
user agents, no mirrors, no wildcards requested from a session; a wildcard is
a decision the user makes in the environment settings).

Status legend: **verified** = tested in this environment on 2026-12-01;
**source** = taken from the yt-dlp / gallery-dl extractor code, not tested
here.

## Toolchain

| Purpose | Hosts | Status |
| --- | --- | --- |
| pip, npm (Deno), apt | pypi.org, files.pythonhosted.org, registry.npmjs.org, Ubuntu mirrors | allowed by default (package managers); verified |
| Whisper model | huggingface.co, us.aws.cdn.hf.co, us.gcp.cdn.hf.co | allowed; verified. Hugging Face redirects to either CDN (a fresh container got us.gcp.cdn.hf.co), so both are needed. setup.sh retries up to 3 times. |
| (added earlier, not needed by the verified path) | cas-bridge.xethub.hf.co, cas-server.xethub.hf.co, transfer.xethub.hf.co, cdn-lfs.hf.co, cdn-lfs-us-1.hf.co | allowed; can be removed |
| skill bootstrap (`git clone`), GitHub files | github.com, raw.githubusercontent.com | reachable by default; verified |

## Platforms

| Platform | Page / API hosts (exact) | Media hosts | Login | Status |
| --- | --- | --- | --- | --- |
| **YouTube** | www.youtube.com (allowed) | `rr<N>---sn-<node>.googlevideo.com` (changes per video/region: needs `*.googlevideo.com`); HLS manifests on manifest.googlevideo.com; thumbnails i.ytimg.com | no (bot checks possible) | **verified**: page, player JS, Deno n/sig challenge solving, format list. Media download blocked (googlevideo not allowed). |
| **Wikimedia Commons** | commons.wikimedia.org (allowed) | upload.wikimedia.org (allowed) | no | **verified**: gallery-dl download + metadata. The API rate-limits anonymous clients (HTTP 429); retries are bounded. |
| **Vimeo** | vimeo.com, player.vimeo.com, api.vimeo.com | `*.vimeocdn.com` (e.g. vod-adaptive-ak.vimeocdn.com, i.vimeocdn.com), sometimes `*.akamaized.net` | no for public videos | source |
| **Instagram** | www.instagram.com, i.instagram.com | `*.cdninstagram.com`, `*.fbcdn.net` | usually yes (`--cookies`) | source |
| **Facebook** | www.facebook.com, m.facebook.com | `*.fbcdn.net` (video-*, scontent-*) | usually yes | source |
| **TikTok** | www.tiktok.com, vm.tiktok.com / vt.tiktok.com (short links) | `*.tiktokcdn.com`, `*.tiktokcdn-us.com`, `v*-webapp-prime.tiktok.com` | sometimes | source |
| **Internet Archive** | archive.org | `ia<N>.us.archive.org` (per item) | no | source |
| Direct file links | the file's host | same | no | verified (raw.githubusercontent.com, 127.0.0.1) |

Every listed platform except Wikimedia Commons serves media from CDN host
names that change per request. Exact-host allowlists therefore cannot make
their downloads reliable; they need the wildcard in the environment settings.
Instagram, Facebook and often TikTok also need a login. Use `--cookies` only
with the user's own account and only for content they may download.

## Finding a missing host

Run the command once. The structured error names the blocked host:

```bash
media-intel download URL --retries 0
# [error] {"stage": "download", "code": "network_blocked", "details": {"host": "…"}, …}
```

YouTube media hosts can be listed without downloading:
`yt-dlp -g -f 18 URL | sed -E 's#^(https?://[^/]+).*#\1#'`.
