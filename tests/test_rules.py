from datetime import date

import pytest

from app import rules
from app.rules import Claim, adjudicate, claim_type, rules_version


def items(**kw):
    return [{"key": k, "label": k, "amount": float(v)} for k, v in kw.items()]


def base(**over):
    d = dict(plan="smart", sum_insured=500000, age=40, first_policy_start=date(2020, 1, 1),
             admission=date(2026, 11, 1), discharge=date(2026, 11, 5), diagnosis="Dengue fever",
             room_type="normal", room_rate=3000, room_days=4, items=items(room_rent=12000, pharmacy=10000),
             network=True)
    d.update(over)
    return Claim(**d)


# ---- v1 rules (policy wording) ------------------------------------------------------
def test_non_payables_removed():
    r = adjudicate(base(items=items(pharmacy=10000, gloves=250, admission_kit=1200)))
    assert r["payable_amount"] == 10000 and "5.1" in r["clauses"]


def test_proportionate_room_rent_deduction_matches_gold_clm003():
    c = Claim(plan="smart", sum_insured=1_000_000, age=50, first_policy_start=date(2022, 12, 23),
              admission=date(2026, 11, 21), discharge=date(2026, 11, 27), diagnosis="Dengue fever",
              room_rate=18000, room_days=6,
              items=items(room_rent=108000, nursing=4800, doctor_visit=7200, pharmacy=11100, diagnostics=4800,
                          consumables=1200, admission_kit=1200, cosmetic=400, attendant=600))
    assert adjudicate(c)["payable_amount"] == 83767


def test_cataract_sublimit_then_senior_copay():
    c = base(plan="senior", age=75, diagnosis="Cataract", items=items(surgeon=50000, pharmacy=40000), room_rate=0)
    assert adjudicate(c)["payable_amount"] == 24000  # 30,000 sub-limit, then 20% co-pay


def test_smart_copay_only_from_61():
    assert adjudicate(base(age=60))["copay_pct"] == 0
    assert adjudicate(base(age=61))["copay_pct"] == 0.10


def test_initial_waiting_period():
    r = adjudicate(base(first_policy_start=date(2026, 10, 20)))
    assert r["payable_amount"] == 0 and "3.1" in r["clauses"]


def test_specific_waiting_period_cataract():
    r = adjudicate(base(diagnosis="Cataract", first_policy_start=date(2025, 6, 1)))
    assert r["payable_amount"] == 0 and "3.2" in r["clauses"]


# ---- M7: version by admission date --------------------------------------------------
def test_cutoff_selects_version():
    assert rules_version(date(2026, 12, 31)) == "v1"
    assert rules_version(date(2027, 1, 1)) == "v2"
    assert rules_version(date(2027, 1, 2)) == "v2"


def test_non_network_copay_example_from_change_request():
    # Senior, non-network, INR 50,000 payable after deductions: 20% + 15% = 35% -> capped 30% -> 35,000 paid
    c = base(plan="senior", age=70, admission=date(2027, 1, 10), discharge=date(2027, 1, 14),
             items=items(pharmacy=50000), room_rate=0, network=False)
    r = adjudicate(c)
    assert r["payable_amount"] == 35000 and r["copay_pct"] == 0.30


def test_non_network_copay_combinations():
    d = dict(admission=date(2027, 1, 10), discharge=date(2027, 1, 14), items=items(pharmacy=10000), room_rate=0)
    assert adjudicate(base(plan="family", network=False, **d))["payable_amount"] == 8500      # 15%
    assert adjudicate(base(plan="smart", age=40, network=False, **d))["payable_amount"] == 8500  # 15%
    assert adjudicate(base(plan="smart", age=65, network=False, **d))["payable_amount"] == 7500  # 10+15=25%
    assert adjudicate(base(plan="senior", age=65, network=False, **d))["payable_amount"] == 7000  # capped 30%
    assert adjudicate(base(plan="smart", age=65, network=True, **d))["payable_amount"] == 9000    # network: 10%


def test_unknown_network_does_not_apply_extra_copay():
    d = dict(admission=date(2027, 1, 10), discharge=date(2027, 1, 14), items=items(pharmacy=10000), room_rate=0)
    assert adjudicate(base(network=None, **d))["payable_amount"] == 10000


def test_non_network_not_applied_before_cutoff():
    c = base(admission=date(2026, 12, 31), discharge=date(2027, 1, 3), items=items(pharmacy=10000), room_rate=0, network=False)
    assert adjudicate(c)["payable_amount"] == 10000


def test_cutoff_day_boundary_same_claim_differs():
    mk = lambda adm: base(plan="family", admission=adm, discharge=adm, items=items(pharmacy=10000), room_rate=0, network=False)
    assert adjudicate(mk(date(2026, 12, 31)))["payable_amount"] == 10000   # v1: no non-network co-pay
    assert adjudicate(mk(date(2027, 1, 1)))["payable_amount"] == 8500      # v2: 15%


def test_daycare_detection():
    a = date(2027, 2, 1)
    assert claim_type(base(admission=a, discharge=a)) == "daycare"
    assert claim_type(base(admission=a, discharge=date(2027, 2, 3), discharge_says_day_care=True)) == "daycare"
    assert claim_type(base(admission=a, discharge=date(2027, 2, 3))) == "inpatient"


def test_daycare_not_recognised_before_cutoff():
    a = date(2026, 12, 20)
    assert claim_type(base(admission=a, discharge=a)) == "inpatient"


def test_daycare_skips_room_cap_but_keeps_other_rules():
    common = dict(plan="smart", sum_insured=300000, age=40, room_rate=9000, room_days=1,
                  items=items(room_rent=9000, nursing=1000, pharmacy=5000, gloves=300, admission_kit=500))
    inpatient = adjudicate(base(admission=date(2027, 3, 1), discharge=date(2027, 3, 3), **common))
    daycare = adjudicate(base(admission=date(2027, 3, 1), discharge=date(2027, 3, 1), **common))
    assert inpatient["payable_amount"] < daycare["payable_amount"]
    assert daycare["payable_amount"] == 15000          # 9000+1000+5000, non-payables (5.1) still removed
    assert daycare["claim_type"] == "daycare" and "5.1" in daycare["clauses"]


def test_daycare_pre_cutoff_keeps_room_cap():
    common = dict(plan="smart", sum_insured=300000, room_rate=9000, room_days=1,
                  items=items(room_rent=9000, nursing=1000, pharmacy=5000))
    r = adjudicate(base(admission=date(2026, 12, 30), discharge=date(2026, 12, 30), **common))
    assert r["claim_type"] == "inpatient" and r["payable_amount"] < 15000


def test_daycare_cataract_sublimit_and_copay_still_apply():
    c = base(plan="senior", age=70, diagnosis="Cataract", admission=date(2027, 4, 1), discharge=date(2027, 4, 1),
             items=items(surgeon=50000, implants=30000), room_rate=0, network=False)
    r = adjudicate(c)
    assert r["claim_type"] == "daycare"
    assert r["payable_amount"] == 21000   # 30,000 sub-limit x (1 - 0.30)


def test_daycare_and_non_network_together():
    c = base(plan="family", admission=date(2027, 5, 5), discharge=date(2027, 5, 5), diagnosis="Dialysis",
             items=items(room_rent=8000, pharmacy=2000, telephone=100), room_rate=8000, room_days=1, network=False)
    r = adjudicate(c)
    assert r["payable_amount"] == 8500  # 10,000 payable, 15% non-network co-pay, no room cap
