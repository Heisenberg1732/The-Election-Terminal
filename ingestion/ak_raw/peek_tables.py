import sys
import pdfplumber

path = sys.argv[1]
start = int(sys.argv[2]) if len(sys.argv) > 2 else 0
end = int(sys.argv[3]) if len(sys.argv) > 3 else start + 1

with pdfplumber.open(path) as pdf:
    for i in range(start, min(end, len(pdf.pages))):
        page = pdf.pages[i]
        print(f"=== page {i} ===")
        tables = page.extract_tables()
        print("num tables:", len(tables))
        for ti, t in enumerate(tables):
            print(f"--- table {ti} ({len(t)} rows) ---")
            for row in t:
                print(row)
        # also try words with position for debugging if no tables
        if not tables:
            print("words sample:", page.extract_words()[:20])
