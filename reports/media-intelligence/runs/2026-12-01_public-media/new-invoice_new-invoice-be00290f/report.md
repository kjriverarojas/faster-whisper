# new-invoice

- **Kind:** video
- **Source:** https://raw.githubusercontent.com/kjriverarojas/explainroo/main/examples/recording-demo/assets/recordings/new-invoice.webm
- **Downloaded with:** yt-dlp
- **Duration:** 00:00:23.360
- **Resolution:** 982x540
- **Scenes / frames:** 4 / 4
- **Keywords:** invoices, invoice, paid, little, ledger, dashboard, customers, settings, jane, doe, customer, amount
- **Media file:** ~/media-library/yt-dlp/Generic/2026-12-01/new-invoice [new-invoice].webm

## Analysis

<!-- claude-analysis:start -->
### Summary
A 23-second silent screen recording of the "Little Ledger" web app (user Jane Doe). The user opens the Invoices page (3 invoices this month, total $2,430), creates a new invoice for Acme Studio for 2,400, saves it, and returns to the list, which now shows 4 invoices and a total of $4,830 with an "Invoice saved" confirmation.

### Key points
- [00:00-00:01] Transition/test pattern (black and white bars), no content.
- [00:01-00:05] Invoices list: #1041 Harbor Books $320 (Paid), #1042 Maple Bakery $1,250 (Paid), #1043 Ridge Cycling $860 (Open); total $2,430.
- [00:05-00:16] "New invoice" form: Customer = Acme Studio, Amount = 2400, Note empty ("What is it for?"), buttons Save invoice / Cancel.
- [00:16-00:23] List updated: new row #1044 Acme Studio $2,400 (Open); total $4,830; toast "Invoice saved".

### Structured notes
- App: Little Ledger. Navigation: Dashboard, Invoices, Customers, Settings.
- Totals check: 320 + 1,250 + 860 = 2,430; plus 2,400 = 4,830 (consistent).
- New invoice status defaults to Open.

### Visual observations
- No audio track, so there is no transcript; all information comes from frames and OCR.
- The Note field was left empty.

### Actionable insights / next steps
- Two open invoices now total $3,260 (#1043 $860 + #1044 $2,400): follow up on payment.
- Consider making the Note field required, or add a description, so the invoice states what it is for.

### Uncertainties
- OCR read the amount field as "2400]" (text cursor); the list confirms $2,400.
- OCR picked up stray characters ("p", "J") from the avatar.
<!-- claude-analysis:end -->

## Contact sheets

![contact sheet](contact_sheet_01.jpg)

## Timeline

| Time | Frame | Speech | On screen |
| --- | --- | --- | --- |
| 00:00:00.000 - 00:00:01.000 | [#0](frames/frame_000_00000_500s.jpg) |  |  |
| 00:00:01.000 - 00:00:05.500 | [#1](frames/frame_001_00002_000s.jpg) |  | Little Ledger / Dashboard / Invoices / Customers / Settings / p Jane Doe / J / Invoices / 3 invoices this month / Number Customer / #1041 Harbor Books / #1042 Maple Bakery / #1043 Ridge Cycling / Total $2,430 / Amount / $320 / $1,250 / $860 / New invoice / Status / Paid / Paid / Open |
| 00:00:05.500 - 00:00:16.000 | [#2](frames/frame_002_00010_500s.jpg) |  | Little Ledger / New invoice / Dashboard Fill in who pays and how much. / Invoices / Customer / Customers / Acme Studio / Settings / Amount / 2400] / Note / What is it for? / Save invoice Cancel / JD Jane Doe |
| 00:00:16.000 - 00:00:23.500 | [#3](frames/frame_003_00017_500s.jpg) |  | Little Ledger / Dashboard / Invoices / Customers / Settings / p Jane Doe / J / Invoices / 4 invoices this month / Number / #1041 / #1042 / #1043 / #1044 / Total $4,830 / Customer / Harbor Books / Maple Bakery / Ridge Cycling / Acme Studio / Amount / $320 / $1,250 / $860 / $2,400 / Status / Paid / Paid / Open / Open / Invoice saved |

## Files

- `onscreen_text.txt`
- `onscreen_text.md`
- `onscreen_text.json`
- `onscreen_text.vtt`
- `combined.srt`
- `combined.vtt`
- `report.md`
- `report.txt`
- `claude_brief.md`
- `analysis.json`
