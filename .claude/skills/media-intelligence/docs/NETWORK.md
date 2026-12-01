# Network permissions

The cloud environment allows only listed hosts (plus package registries).
A blocked host shows up as `403 Forbidden (agent proxy: no rule or network
setting allows this host)` or `CONNECT tunnel failed, response 403`.
Ask the user before any change; changes are made in the environment
settings (exact host names, no wildcards from Claude).

## Needed by the toolchain itself

| Purpose | Hosts | Status |
| --- | --- | --- |
| pip packages | pypi.org, files.pythonhosted.org | allowed by default (package managers) |
| apt (Tesseract, espeak-ng) | Ubuntu mirrors | allowed by default (package managers) |
| Whisper model download | huggingface.co, us.aws.cdn.hf.co | allowed |
| (also added, may be unused) | cas-bridge.xethub.hf.co, cas-server.xethub.hf.co, transfer.xethub.hf.co, cdn-lfs.hf.co, cdn-lfs-us-1.hf.co | allowed |
| skill bootstrap (`git clone`) | github.com | reachable |
| direct files on GitHub | raw.githubusercontent.com | reachable |

## Needed per content source (add only for sites the user is authorized to use)

| Source | Hosts |
| --- | --- |
| Wikimedia Commons | commons.wikimedia.org, upload.wikimedia.org (allowed). The API rate-limits anonymous clients (HTTP 429). |
| YouTube | www.youtube.com, i.ytimg.com, and media on `rr…---sn-….googlevideo.com`. The media host names change per video, so a wildcard `*.googlevideo.com` is needed; that is a decision for the Settings page. yt-dlp also needs Deno (or another JS runtime) for YouTube. |
| Vimeo | vimeo.com, player.vimeo.com, vod-adaptive-ak.vimeocdn.com (CDN names vary) |
| Internet Archive | archive.org and the `iaNNNNNN.us.archive.org` storage host of each item |
| Any other site | the page host plus its media/CDN hosts; run once, read the blocked host from the error, then ask |

Local files and `http://127.0.0.1` URLs need no network permission.
