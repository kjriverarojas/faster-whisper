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
