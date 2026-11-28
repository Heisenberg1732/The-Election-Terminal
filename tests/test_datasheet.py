from app.services import datasheet_pdf as ds


def test_flatten_list_of_records_and_nested_children():
    data = {"seats": 10, "parties": [{"name": "A", "votes": 1000, "color": "#fff", "photo": "x.jpg"}, {"name": "B", "votes": 5}],
            "regions": {"r1": {"name": "R1", "results": [{"p": "A", "v": 1}]}, "r2": {"name": "R2", "results": [{"p": "B", "v": 2}]}}}
    tables = {t.title: t for t in ds.flatten_json("X", data)}
    assert tables["X — overview"].rows == [["Seats", "10"]]
    parties = tables["X › Parties"]
    assert parties.headers == ["Name", "Votes"]  # colour and photo are presentation, not data
    assert parties.rows == [["A", "1,000"], ["B", "5"]]
    results = tables["X › Regions › Results"]
    assert results.headers == ["Record", "P", "V"] and results.rows == [["r1", "A", "1"], ["r2", "B", "2"]]


def test_mixed_dictionary_is_not_mistaken_for_table_rows():
    data = {"meta": {"a": 1, "b": 2}, "national": {"x": 1, "y": 2, "z": 3}, "regions": {"q": {"k": 1}}}
    tables = {t.title: t for t in ds.flatten_json("S", data)}
    fields = [r[0] for r in tables["S — overview"].rows]
    assert "Meta › a" in fields and "National › z" in fields  # small dictionaries become fields of the overview, not rows
    assert "S › Regions" in tables


def test_formatting():
    assert ds.fmt(1234567) == "1,234,567" and ds.fmt(12.345) == "12.35" and ds.fmt(None) == "—" and ds.fmt(True) == "Yes"
    assert ds.nice_header("avgPct") == "Avg Pct" and ds.nice_header("party_id") == "Party id"


def test_every_data_file_gets_a_source_note():
    import json
    for p in sorted(ds.DATA_DIR.glob("*.json")):
        if p.name in ds.SKIP_FILES or p.name.startswith("us_"):
            continue
        assert ds.source_for(p.name, json.loads(p.read_text(encoding="utf-8"))).strip()


def test_small_pdf_builds(tmp_path):
    sheet = ds.Sheet()
    sheet.heading("Part", 0)
    sheet.table(ds.TableSpec("T", ["A", "B"], [["1", "x"], ["2", "y"]], source="Somewhere"))
    doc = ds.Doc(str(tmp_path / "t.pdf"))
    doc.build(sheet.story)
    assert (tmp_path / "t.pdf").read_bytes().startswith(b"%PDF")
