"""SOAP adapter contract tests using responses captured from the real sandbox (faults are HTTP 500
with <detail><core:ErrorCode>)."""
import httpx

from app.soap import CoreClient, CoreError

H = '<?xml version="1.0"?><soapenv:Envelope xmlns:soapenv="http://schemas.xmlsoap.org/soap/envelope/" xmlns:core="http://starrhealth.example/core/v1"><soapenv:Body>%s</soapenv:Body></soapenv:Envelope>'
LOGIN = H % "<core:LoginResponse><core:SessionToken>tok%d</core:SessionToken><core:ExpiresInSeconds>300</core:ExpiresInSeconds></core:LoginResponse>"
POLICY = H % ("<core:GetPolicyResponse><core:Policy><core:PolicyNumber>STH2400074</core:PolicyNumber><core:Plan>SMART</core:Plan>"
              "<core:MemberName>Geeta Menon</core:MemberName><core:Age>52</core:Age><core:Gender>F</core:Gender>"
              "<core:DateOfBirth>1974-03-09</core:DateOfBirth><core:SumInsured>500000</core:SumInsured>"
              "<core:FirstPolicyStartDate>2024-01-20</core:FirstPolicyStartDate></core:Policy></core:GetPolicyResponse>")
FAULT = H % ("<soapenv:Fault><faultcode>soapenv:Client</faultcode><faultstring>x</faultstring>"
             "<detail><core:ErrorCode>%s</core:ErrorCode></detail></soapenv:Fault>")
SUBMIT = H % "<core:SubmitClaimDecisionResponse><core:ReferenceNumber>REF1</core:ReferenceNumber><core:Status>RECORDED</core:Status></core:SubmitClaimDecisionResponse>"


def client(handler):
    c = CoreClient(base_url="http://core", user="u", password="p", backoff=0.0)
    c.http = httpx.Client(transport=httpx.MockTransport(handler))
    return c


def test_relogin_on_session_expired_and_policy_parse():
    state = {"logins": 0, "policy_calls": 0}

    def h(req):
        body = req.content.decode()
        if "<Login" in body:
            state["logins"] += 1
            return httpx.Response(200, text=LOGIN % state["logins"])
        state["policy_calls"] += 1
        if state["policy_calls"] == 1:
            return httpx.Response(500, text=FAULT % "SESSION_EXPIRED")
        return httpx.Response(200, text=POLICY)

    p = client(h).get_policy("STH2400074")
    assert state["logins"] == 2 and p["plan"] == "SMART" and p["sum_insured"] == 500000


def test_system_busy_is_retried_then_succeeds():
    n = {"i": 0}

    def h(req):
        if "<Login" in req.content.decode():
            return httpx.Response(200, text=LOGIN % 1)
        n["i"] += 1
        return httpx.Response(500, text=FAULT % "SYSTEM_BUSY") if n["i"] < 3 else httpx.Response(200, text=SUBMIT)

    out = client(h).submit_decision("CLM001", "partial", 1000, "r")
    assert out["reference"] == "REF1" and n["i"] == 3


def test_policy_not_found_is_not_retried():
    n = {"i": 0}

    def h(req):
        if "<Login" in req.content.decode():
            return httpx.Response(200, text=LOGIN % 1)
        n["i"] += 1
        return httpx.Response(500, text=FAULT % "POLICY_NOT_FOUND")

    try:
        client(h).get_policy("NOPE")
        assert False
    except CoreError as e:
        assert e.code == "POLICY_NOT_FOUND" and n["i"] == 1


def test_request_id_is_deterministic_and_changes_with_decision_or_revision():
    a = CoreClient.request_id("C1", "partial", 100, 1)
    assert a == CoreClient.request_id("C1", "partial", 100, 1)
    assert a != CoreClient.request_id("C1", "partial", 101, 1) != CoreClient.request_id("C1", "partial", 100, 2)


def test_proactive_session_refresh_after_23_calls():
    state = {"logins": 0}

    def h(req):
        if "<Login" in req.content.decode():
            state["logins"] += 1
            return httpx.Response(200, text=LOGIN % state["logins"])
        return httpx.Response(200, text=POLICY)

    c = client(h)
    for _ in range(30):
        c.get_policy("STH2400074")
    assert state["logins"] == 2  # re-login before the 25-call limit is ever hit
