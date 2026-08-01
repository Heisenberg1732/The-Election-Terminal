import json

manifest = []

# 2002: both Senate and Governor live in the same sovc{N}.pdf per district
for n in range(1, 41):
    manifest.append({
        "url": f"https://www.elections.alaska.gov/Core/Archive/02GENR/data/sovc{n}.pdf",
        "out": f"02GENR_sovc{n}.pdf",
    })

# 2004: Senate only
for n in range(1, 41):
    manifest.append({
        "url": f"https://www.elections.alaska.gov/results/04GENR/data/sovc/hd{n}.pdf",
        "out": f"04GENR_hd{n}.pdf",
    })

# 2006: Governor only
for n in range(1, 41):
    manifest.append({
        "url": f"https://www.elections.alaska.gov/results/06GENR/data/sovc/hd{n}.pdf",
        "out": f"06GENR_hd{n}.pdf",
    })

# 2008: Senate only
for n in range(1, 41):
    manifest.append({
        "url": f"https://www.elections.alaska.gov/results/08GENR/data/sovc/hd{n}.pdf",
        "out": f"08GENR_hd{n}.pdf",
    })

# 2010: Senate (sovc) + Governor (sovcOF)
for n in range(1, 41):
    manifest.append({
        "url": f"https://www.elections.alaska.gov/results/10GENR/data/sovc/hd{n}.pdf",
        "out": f"10GENR_sovc_hd{n}.pdf",
    })
    manifest.append({
        "url": f"https://www.elections.alaska.gov/results/10GENR/data/sovcOF/hd{n}.pdf",
        "out": f"10GENR_sovcOF_hd{n}.pdf",
    })

with open("manifest.json", "w", encoding="utf-8") as f:
    json.dump(manifest, f, indent=1)

print(f"Wrote manifest with {len(manifest)} files")
