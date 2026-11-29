import random

import pytest

from qcogate.dataquality import DataIssue, check_text


def codes(name, text):
    return [i.code for i in check_text(name, text)]


# ---------------- positives ----------------

@pytest.mark.parametrize("text", [
    "Invoice date: 2026-13-05",
    "Shipped 2027-02-29",
    "Due 30 February 2027",
    "Due 31st November 2026",
    "Due February 30, 2027",
    "Due Feb 30 2027",
    "Paid on 31/13/2026",
    "Paid on 31/11/2026",
])
def test_invalid_date_positive(text):
    assert "INVALID_DATE" in codes("a.txt", text)


def test_invalid_date_ics_and_letter_o():
    ics = "BEGIN:VEVENT\nDTSTART;TZID=Europe/London:20260230T090000\nEND:VEVENT\n"
    assert "INVALID_DATE" in codes("a.ics", ics)
    iss = check_text("a.txt", "Invoice date: 12 March 20O4")
    assert any(i.detail == "year '20O4' contains a letter O, not a zero" for i in iss)
    assert "INVALID_DATE" in codes("a.json", '{"year": "2O24"}')


def test_date_range():
    ics = ("BEGIN:VEVENT\nDTSTART:20260301T100000Z\nDTEND:20260301T090000Z\nEND:VEVENT\n")
    assert codes("cal.ics", ics) == ["INVALID_DATE_RANGE"]
    ok = ics.replace("T090000", "T110000")
    assert check_text("cal.ics", ok) == []


def test_csv_malformed():
    csv_text = 'a,b,c\n1,2,3\n4,5\n6;7;8\n9,"x,3\n'
    iss = check_text("x.csv", csv_text)
    assert [i.code for i in iss] == ["MALFORMED_CSV"] * 3
    assert "3" in iss[0].detail.split("rows")[1] or "rows 3" in iss[0].detail


def test_csv_duplicate_id():
    iss = check_text("x.csv", "id,name\nA1,x\nA2,y\nA1,z\n")
    assert [i.code for i in iss] == ["DUPLICATE_ID"]
    assert "A1" in iss[0].detail and "4" in iss[0].detail


def test_csv_total_mismatch():
    text = "date,desc,amount\n2026-01-01,a,100.00\n2026-01-02,b,(12.50)\n2026-01-03,c,£711.65\nn/a,Grand total,800.00\n"
    iss = check_text("x.csv", text)
    assert [i.code for i in iss] == ["TOTAL_MISMATCH"]
    assert "800.00" in iss[0].detail and "799.15" in iss[0].detail


def test_json_truncated_and_recovery():
    text = '[{"id": 1, "v": "a"}, {"id": 2, "v": "b"}, {"id": 3, "v": "c'
    iss = check_text("x.json", text)
    assert iss[0].code == "MALFORMED_JSON"
    assert "appears truncated" in iss[0].detail
    assert "2 complete records recoverable" in iss[0].detail


def test_json_duplicate_id_and_o_year():
    iss = check_text("x.json", '[{"id": 7}, {"id": 7}]')
    assert [i.code for i in iss] == ["DUPLICATE_ID"]
    iss = check_text("x.json", '{"items": [{"id": 1, "issue_date": "20O4-01-01"}]}')
    assert [i.code for i in iss] == ["INVALID_DATE"]


def test_text_total_mismatch():
    text = "Subtotal: £72.50\nVAT (20%): £8.20\nTotal due: £94.20\n"
    iss = check_text("inv.txt", text)
    assert [i.code for i in iss] == ["TOTAL_MISMATCH"]
    assert iss[0].detail == "Subtotal 72.50 + VAT 8.20 = 80.70, but the stated total is 94.20"


def test_line_arithmetic():
    iss = check_text("inv.eml", "3 x 10.00 = 35.00\n2 @ 4.50 = 9.00\n")
    assert [i.code for i in iss] == ["TOTAL_MISMATCH"]
    assert "35.00" in iss[0].detail


# ---------------- negatives ----------------

def test_clean_invoice():
    text = ("Invoice 1001\nDate: 2026-03-14\n2 x 10.00 = 20.00\n3 @ 17.50 = 52.50\n"
            "Subtotal: £72.50\nVAT (20%): £14.50\nTotal due: £87.00\n")
    assert check_text("inv.txt", text) == []


def test_valid_dates():
    text = "Leap day 29 February 2028, also 2028-02-29, Feb 29 2028, 13/02/2026, 12/31/2026."
    assert check_text("a.txt", text) == []
    ics = "BEGIN:VEVENT\nDTSTART:20280229T090000Z\nDTEND:20280229T100000Z\nEND:VEVENT\n"
    assert check_text("a.ics", ics) == []


def test_clean_csv():
    text = "id,desc,amount\n1,a,100.00\n2,b,\"1,200.50\"\n3,c,(20.50)\n,Total,1280.00\n"
    assert check_text("x.csv", text) == []


def test_valid_json():
    assert check_text("x.json", '[{"id": 1, "date": "2026-01-31"}, {"id": 2, "year": 2026}]') == []


def test_prose():
    assert check_text("a.txt", "The total date of the meeting was agreed. Total cost is unknown; date TBC.") == []


def test_emoji_and_currency():
    text = "Price 💰 €1,234.50 ✅ £5 $7 ₹100 Rs. 20 INR 30 🎉 total paid 🚀\nTotal: 💶"
    assert check_text("a.txt", text) == []


# ---------------- robustness ----------------

@pytest.mark.parametrize("name", ["a.txt", "a.csv", "a.json", "a.ics", "a.eml", "noext", ""])
def test_never_raises(name):
    rnd = random.Random(1)
    garbage = bytes(rnd.randrange(256) for _ in range(5000)).decode("utf-8", errors="replace")
    for t in (garbage, "", "x" * 1_000_000, ("a,b\n" * 250_000), "[" * 100_000):
        res = check_text(name, t)
        assert isinstance(res, list) and len(res) <= 12
        assert all(isinstance(i, DataIssue) and len(i.detail) <= 240 for i in res)


def test_crlf_ics_dotted_tax_lines_and_key_columns():
    ics = "BEGIN:VEVENT\r\nDTSTART;TZID=Europe/Paris:20270230T100000\r\nDTEND;TZID=Europe/Paris:20270230T080000\r\nEND:VEVENT\r\n"
    codes = {i.code for i in check_text("x.ics", ics)}
    assert {"INVALID_DATE", "INVALID_DATE_RANGE"} <= codes
    bill = "Subtotal ............ 80.70\nVAT at 0% ........... 0.00\nTotal due ........... 94.20\n"
    assert [i.code for i in check_text("bill.txt", bill)] == ["TOTAL_MISMATCH"]
    ok = "Subtotal ............ 100.00\nGST @ 18% on goods .. 18.00\nTotal due ........... 118.00\n"
    assert check_text("ok.txt", ok) == []
    log = "sensor_id,ts,temp\n" + "\n".join(f"S{i % 3},2026-01-0{1 + i % 9},4.0" for i in range(12))
    assert not [i for i in check_text("log.csv", log) if i.code == "DUPLICATE_ID"]       # repeating sensor ids are normal
    tx = "txn_id,amount\nT1,5\nT2,6\nT3,7\nT3,8\nT5,9\n,4\nT7,1\nT8,2\n"
    codes = [i.code for i in check_text("tx.csv", tx)]
    assert "DUPLICATE_ID" in codes and "MALFORMED_CSV" in codes                       # dup key + blank key
