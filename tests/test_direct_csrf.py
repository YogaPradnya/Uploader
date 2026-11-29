from uploader.direct import _csrf_field_from_page, _ctx_csrf_cookie, _save_resp_error


class _FakeResp:
    def __init__(self, body=None, explode=False):
        self._body = body
        self._explode = explode

    def json(self):
        if self._explode:
            raise ValueError("no json")
        return self._body


def test_save_resp_error():
    assert _save_resp_error(_FakeResp({"error": True, "message": "Name sudah ada."})) == "Name sudah ada."
    assert _save_resp_error(_FakeResp({"error": False, "id": 539})) == ""
    assert _save_resp_error(_FakeResp({"error": True})) != ""
    assert _save_resp_error(_FakeResp(explode=True)) == ""


class _FakePage:
    def __init__(self, html):
        self._h = html

    def content(self):
        return self._h


class _FakeCtx:
    def __init__(self, cookies):
        self._c = cookies

    def cookies(self):
        return self._c


def test_csrf_from_page():
    html = '<script>var csrfName = "animein_csrf"; var csrfHash = "abc123";</script>'
    assert _csrf_field_from_page(_FakePage(html)) == ("animein_csrf", "abc123")


def test_csrf_fallback():
    assert _csrf_field_from_page(_FakePage("<html></html>")) == ("animein_csrf", "")
    assert _csrf_field_from_page(None) == ("animein_csrf", "")


def test_ctx_csrf_cookie():
    ctx = _FakeCtx([{"name": "ci_session", "value": "x"},
                    {"name": "animein_csrf_cookie", "value": "tok"}])
    assert _ctx_csrf_cookie(ctx) == ("animein_csrf_cookie", "tok")
    assert _ctx_csrf_cookie(_FakeCtx([])) == ("", "")
