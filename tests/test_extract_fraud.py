from datetime import date

from app.extract import classify_page, parse_bill, parse_discharge
from app.fraud import fraud_flags

BILL = """Apollo Lite Clinic
FINAL BILL / INVOICE
Bill No: APO/2026/17113
Bill Date: 2026-11-27
Patient: Geeta Menon
Age / Sex: 52/F
Policy No: STH2400074
Admitted: 2026-11-21
Discharged: 2026-11-27
Room: Single room @ Rs 5,000/day x 6
Particulars Amount (Rs)
Room rent 30,000.00
Nursing charges 4,800.00
Telephone charges 400.00
Gloves 250.00 .
Attendant charges 600. 00
TOTAL 36,050.00
"""


def test_classify():
    assert classify_page(BILL) == "bill"
    assert classify_page("DISCHARGE SUMMARY\nDate of discharge: 2026-01-01") == "discharge"
    assert classify_page("STARR HEALTH INSURANCE\nMember: A") == "id"


def test_bill_parsing_survives_ocr_noise_and_telephone_label():
    b = parse_bill(BILL)
    keys = {i["key"] for i in b["items"]}
    assert {"telephone", "gloves", "attendant", "room_rent"} <= keys   # 'phone' must not be treated as a header
    assert b["printed_total"] == 36050 and b["lines_sum"] == 36050


def test_ocr_paise_noise_is_floored():
    b = parse_bill("Admission kit 400.90\nTOTAL 400.00")
    assert b["items"][0]["amount"] == 400 and b["printed_total"] == 400


def test_discharge_parse_with_semicolon_and_daycare():
    d = parse_discharge("Name: 2 Anita Das ,\nDate of admission: 2027-01-05\nDate of discharge: 2027-01-05\n"
                        "Diagnosis; Cataract (H25.9)\nProcedure: Day care phaco\n")
    assert d["patient"] == "Anita Das" and d["diagnosis"] == "Cataract" and d["day_care_text"]


def f(**kw):
    base = dict(admission_date=date(2026, 11, 1), discharge_date=date(2026, 11, 5), bills=[], names={}, bill_dates=[])
    base.update(kw)
    return base


def test_fraud_total_mismatch():
    flags, _ = fraud_flags(f(bills=[{"bill_no": "A1", "total": 97250, "lines_sum": 57250}]), [], "C1")
    assert flags == ["total_mismatch"]


def test_fraud_impossible_dates():
    flags, _ = fraud_flags(f(discharge_date=date(2026, 10, 14)), [], "C1")
    assert "impossible_dates" in flags


def test_fraud_duplicate_bill_across_claims_but_not_within_same_claim():
    mine = f(bills=[{"bill_no": "A1", "total": 10, "lines_sum": 10}])
    assert "duplicate_bill" in fraud_flags(mine, [{"claim_id": "C0", "bill_no": "A1"}], "C1")[0]
    assert "duplicate_bill" not in fraud_flags(mine, [{"claim_id": "C1", "bill_no": "A1"}], "C1")[0]


def test_fraud_name_and_age_mismatch():
    flags, _ = fraud_flags(f(names={"id": "Rekha Bhatt", "discharge": "Rekha Rao"}), [], "C1")
    assert "name_age_mismatch" in flags
    flags, _ = fraud_flags(f(discharge_age=37, age_from_dob=51), [], "C1")
    assert "name_age_mismatch" in flags
    flags, _ = fraud_flags(f(names={"id": "Anita Iyer", "bill": "Anita lyer"}, discharge_age=63, age_from_dob=62), [], "C1")
    assert flags == []   # OCR slips and off-by-one ages are not fraud
