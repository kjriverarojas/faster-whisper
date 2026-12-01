# Brief for Claude: aviso_notice

Read `analysis.json` (full data) and look at the contact sheets / frames below. Then write `analysis.md` in this folder with these sections, grounded only in what the transcript, on-screen text and frames show (quote timestamps like [mm:ss]):

1. **Summary** (3-6 sentences, in the content's language unless asked otherwise)
2. **Key points** with timestamps
3. **Structured notes** (topics → details; people, places, numbers, dates)
4. **Visual observations** (what the frames show that speech does not)
5. **Actionable insights / next steps**
6. **Uncertainties** (low-confidence OCR or speech, gaps)

Then run: `python3 <skill>/scripts/media_intel.py attach-analysis <scratch>/mi-selftest/out/aviso_notice` to merge it into report.md, report.txt and analysis.json.

## Facts
- kind: image; duration: None
- keywords: reunión, lunes, meeting, room, bring, report
- image <scratch>/mi-selftest/library/gallery-dl/directlink/2026-12-01/127.0.0.1:36759__aviso_notice.png: Reunión el lunes 9:00 / Meeting room B bring the report
