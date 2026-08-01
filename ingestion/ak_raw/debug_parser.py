import sys
import pdfplumber
from sovc_parser import _find_office_blocks, _find_pages_with_marker, _NUMERIC_ROW_RE

fn = sys.argv[1]
markers = set(sys.argv[2:])

with pdfplumber.open(fn) as pdf:
    pages = _find_pages_with_marker(pdf, markers)
    print("pages with marker:", pages)
    if not pages:
        # print raw lines of page 0 for inspection
        text = pdf.pages[0].extract_text() or ""
        lines = {l.strip() for l in text.split("\n")}
        print("page0 lines sample:", list(lines)[:40])
    else:
        page_idx = max(pages)
        text = pdf.pages[page_idx].extract_text() or ""
        raw_lines = [l.strip() for l in text.split("\n") if l.strip()]
        blocks, last_idx = _find_office_blocks(raw_lines)
        print("blocks found:", [(b.name, b.parties) for b in blocks])
        print("last_marker_idx:", last_idx, "of", len(raw_lines))
        data_lines = raw_lines[last_idx+1:]
        print("data_lines:", data_lines[-5:])
