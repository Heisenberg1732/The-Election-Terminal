"""Peek at the structure of an AK results PDF: print number of pages and
the text of a couple of sample pages, to figure out table layout before
writing a full parser. Usage: python peek_pdf.py <file.pdf> [page_start] [page_end]
"""
import sys
import pdfplumber

path = sys.argv[1]
start = int(sys.argv[2]) if len(sys.argv) > 2 else 0
end = int(sys.argv[3]) if len(sys.argv) > 3 else start + 2

with pdfplumber.open(path) as pdf:
    print("num pages:", len(pdf.pages))
    for i in range(start, min(end, len(pdf.pages))):
        print(f"--- page {i} ---")
        print(pdf.pages[i].extract_text())
