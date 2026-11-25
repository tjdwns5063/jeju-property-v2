from pathlib import Path
from threading import Event

import pytest

from scripts.identity.complex_identity_addresses import lot_key
from scripts.identity.complex_register_capture import operation, page_values, response_body


def test_stated_parcel_keeps_mountain_and_respects_legal_code():
    codes = {"애월읍 광령리": ("5011025321", 1), "연동": ("5011013700", 2)}
    assert lot_key("제주도 제주시 애월읍 광령리 산 15-2 별칭", codes) == "50110-25321-1-0015-0002"
    assert lot_key("제주 제주시 연동 261-37 외 5필지", codes) == "50110-13700-0-0261-0037"
    assert lot_key("제주도 제주시 애월읍 광령리", codes) is None
    assert lot_key("제주도 제주시 연동 261-37-2", codes) is None
    assert lot_key("제주도 서귀포시 연동 261-37", codes) is None


def test_gateway_failures_and_zero_row_success_are_distinct():
    assert response_body(b'{"OpenAPI_ServiceResponse":{"cmmMsgHeader":{"returnReasonCode":"23"}}}') == ("23", None)
    response = {"totalCount": 0, "numOfRows": 300, "pageNo": 1, "items": {"item": []}}
    assert page_values(response, 1) == (0, 300, [])
    with pytest.raises(ValueError, match="PAGE_COUNT_OR_ECHO"):
        page_values(response, 2)
    with pytest.raises(ValueError, match="PAGE_COUNT_OR_ECHO"):
        page_values({**response, "totalCount": 1}, 1)


def test_resume_reuses_a_checked_page(tmp_path, monkeypatch):
    calls = []

    class Pace:
        def wait(self):
            pass

    class Reply:
        ok = True
        status_code = 200
        content = (b'{"response":{"header":{"resultCode":"00"},"body":'
                   b'{"totalCount":0,"numOfRows":300,"pageNo":1,"items":{"item":[]}}}}')

    def request(url, **kwargs):
        calls.append(url)
        return Reply()

    monkeypatch.setattr("scripts.identity.complex_register_capture.requests.get", request)
    key = "50110-13700-0-0261-0037"
    root = Path(tmp_path)
    for _ in range(2):
        report, observed = operation(root, root, key, "title", "fixture-key", Event(), 300, Pace())
        assert report["total"] == report["rows"] == 0
        assert report["problems"] == observed == []
    assert len(calls) == 1
