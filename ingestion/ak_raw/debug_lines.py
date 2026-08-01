import sys
import pdfplumber

fn = sys.argv[1]
page_idx = int(sys.argv[2])

with pdfplumber.open(fn) as pdf:
    text = pdf.pages[page_idx].extract_text() or ""
lines = [l.strip() for l in text.split("\n") if l.strip()]
for i, l in enumerate(lines):
    print(i, repr(l))
