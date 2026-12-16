from aibar.providers import zai


class Response:
    status_code = 200
    content = b"{}"

    def __init__(self, body):
        self.body = body

    def json(self):
        return self.body


def test_fetch_adds_reset_counts_to_existing_quota(monkeypatch):
    calls = []

    def get(url, **kwargs):
        calls.append((url, kwargs))
        if url.endswith(zai.QUOTA_PATH):
            return Response({"code": 200, "success": True, "data": {"limits": [
                {"type": "TOKENS_LIMIT", "unit": 3, "number": 5, "percentage": 22},
            ]}})
        return Response({"code": 200, "success": True, "data": {
            "fiveHourResets": [{"available": True}, {"available": False}],
            "weekResets": [],
        }})

    monkeypatch.setattr(zai.requests, "get", get)
    snap = zai.fetch({"zai_api_key": "test-key-not-real"})
    assert snap.error is None
    assert snap.session_percent == 22
    assert [(ticket.label, ticket.count) for ticket in snap.reset_tickets] == [
        ("5 часов", 1), ("Неделя", 0),
    ]
    assert calls[1][0] == zai.HOSTS["global"] + zai.RESET_INVENTORY_PATH
    assert calls[1][1]["params"] == {"targetType": "PERSONAL"}
    assert not calls[1][1]["allow_redirects"]


def test_unrecognized_inventory_is_not_a_zero_balance(monkeypatch):
    monkeypatch.setattr(zai.requests, "get", lambda *args, **kwargs: Response({
        "code": 200, "success": True, "data": {"fiveHourResets": [{"available": None}]},
    }))
    assert [t.count for t in zai._reset_tickets(zai.HOSTS["global"], {})] == [None, None]
