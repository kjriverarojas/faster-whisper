# Brief for Claude: new-invoice

Read `analysis.json` (full data) and look at the contact sheets / frames below. Then write `analysis.md` in this folder with these sections, grounded only in what the transcript, on-screen text and frames show (quote timestamps like [mm:ss]):

1. **Summary** (3-6 sentences, in the content's language unless asked otherwise)
2. **Key points** with timestamps
3. **Structured notes** (topics → details; people, places, numbers, dates)
4. **Visual observations** (what the frames show that speech does not)
5. **Actionable insights / next steps**
6. **Uncertainties** (low-confidence OCR or speech, gaps)

Then run: `python3 <skill>/scripts/media_intel.py attach-analysis /home/user/faster-whisper/reports/media-intelligence/runs/2026-12-01_public-media/new-invoice_new-invoice-be00290f` to merge it into report.md, report.txt and analysis.json.

## Facts
- kind: video; duration: 23.36
- keywords: invoices, invoice, paid, little, ledger, dashboard, customers, settings, jane, doe, customer, amount, open, month, number, harbor, books, maple, bakery, ridge

## Contact sheets
- /home/user/faster-whisper/reports/media-intelligence/runs/2026-12-01_public-media/new-invoice_new-invoice-be00290f/contact_sheet_01.jpg

## Timeline (condensed)
- [00:00:00.000 - 00:00:01.000] frames [0]
- [00:00:01.000 - 00:00:05.500] frames [1] — screen: Little Ledger / Dashboard / Invoices / Customers / Settings / p Jane Doe / J / Invoices / 3 invoices this month / Number Customer / #1041 Harbor Books / #1042 Maple Bakery / #1043 Ridge Cycling / Total $2,430 / Amount / $320 / $1,250 / $860 / New invoice / Status / Paid / Paid / Open
- [00:00:05.500 - 00:00:16.000] frames [2] — screen: Little Ledger / New invoice / Dashboard Fill in who pays and how much. / Invoices / Customer / Customers / Acme Studio / Settings / Amount / 2400] / Note / What is it for? / Save invoice Cancel / JD Jane Doe
- [00:00:16.000 - 00:00:23.500] frames [3] — screen: Little Ledger / Dashboard / Invoices / Customers / Settings / p Jane Doe / J / Invoices / 4 invoices this month / Number / #1041 / #1042 / #1043 / #1044 / Total $4,830 / Customer / Harbor Books / Maple Bakery / Ridge Cycling / Acme Studio / Amount / $320 / $1,250 / $860 / $2,400 / Status / Paid / Paid / Open / Open / Invoice saved
