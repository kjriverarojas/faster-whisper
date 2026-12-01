# Brief for Claude: dns-poster

Read `analysis.json` (full data) and look at the contact sheets / frames below. Then write `analysis.md` in this folder with these sections, grounded only in what the transcript, on-screen text and frames show (quote timestamps like [mm:ss]):

1. **Summary** (3-6 sentences, in the content's language unless asked otherwise)
2. **Key points** with timestamps
3. **Structured notes** (topics → details; people, places, numbers, dates)
4. **Visual observations** (what the frames show that speech does not)
5. **Actionable insights / next steps**
6. **Uncertainties** (low-confidence OCR or speech, gaps)

Then run: `python3 <skill>/scripts/media_intel.py attach-analysis <scratch>/real/out/dns-poster` to merge it into report.md, report.txt and analysis.json.

## Facts
- kind: image; duration: 0.04
- keywords: com, address, example, resolver, servers, browser, saved, next, request, name, server, explainroo
- image <scratch>/real/library/gallery-dl/directlink/2026-12-01/raw.githubusercontent.com_kjriverarojas_explainroo_main_docs_media_dns-poster.jpg: What is the address of example.com? Y / Resolver / the IP address .com servers / E / your browser / 8 / saved for the next request / Name server / explainroo.com
