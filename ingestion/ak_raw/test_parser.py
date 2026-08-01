from sovc_parser import extract_office_total, classify_votes

SENATE = {"US SENATE", "US SENATOR"}
GOV = {"GOVERNOR/LT GOVERNOR"}

cases = [
    ("02GENR_sovc1.pdf", SENATE, "2002 HD1 Senate (expect STEVENS/REP=516, VONDERSAAR/DEM=81, other=689-516-81=92)"),
    ("02GENR_sovc1.pdf", GOV, "2002 HD1 Governor (expect MURKOWSKI/LEMAN REP=427, ULMER/HALL DEM=237, total 697)"),
    ("04GENR_hd1.pdf", SENATE, "2004 HD1 Senate (expect MURKOWSKI REP=5178, KNOWLES DEM=4173, total 9821)"),
    ("06GENR_hd1.pdf", GOV, "2006 HD1 Governor (expect PALIN REP=2467, KNOWLES DEM=1831, total 4956)"),
    ("08GENR_hd1.pdf", SENATE, "2008 HD1 Senate (expect STEVENS REP=3352, BEGICH DEM=3312ish total 6730)"),
    ("10GENR_sovc_hd1.pdf", SENATE, "2010 HD1 Senate (expect MILLER REP=2484, MCADAMS DEM=1776, total 5427)"),
    ("10GENR_sovcOF_hd1.pdf", GOV, "2010 HD1 Governor (expect PARNELL REP=3464, BERKOWITZ DEM=1650, total 5324)"),
]

for fn, markers, desc in cases:
    print("===", desc)
    r = extract_office_total(fn, markers)
    if r is None:
        print("  NOT FOUND")
        continue
    rep, dem, other = classify_votes(r["parties"], r["candidate_votes"], r["writein_votes"])
    print(f"  office={r['office_name']!r} parties={r['parties']} cand_votes={r['candidate_votes']} writein={r['writein_votes']}")
    print(f"  rep={rep} dem={dem} other={other} total={rep+dem+other}")
