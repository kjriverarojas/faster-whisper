### Summary
Wikimedia Commons "File:Example.jpg", current revision (2010-03-14, uploaded by Bdk, public domain, 172x178): red text "just an Example" written diagonally on a light grey background.

### Visual observations
- The text is rotated about 45°, which is why OCR found no text.

### Actionable insights / next steps
- For rotated text, an OCR pass with orientation detection (Tesseract `--psm 0`/OSD) or deskewing would be needed; not implemented.

### Uncertainties
- The text was read from the image by eye, not by OCR.
