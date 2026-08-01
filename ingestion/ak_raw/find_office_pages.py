import sys
import pdfplumber

fn = sys.argv[1]
needles = sys.argv[2:]

with pdfplumber.open(fn) as pdf:
    for i, pg in enumerate(pdf.pages):
        t = pg.extract_text() or ""
        for off in needles:
            if off in t:
                print("page", i, off)
