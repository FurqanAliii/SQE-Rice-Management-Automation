import base64
import json
import sys
from types import SimpleNamespace

import pytest
from django.test import override_settings

from core.services.bill_scan import BillScanError, MAX_UPLOAD_BYTES, read_bill_with_ai


class FakeAnthropicError(Exception):
    pass


class FakeClient:
    def __init__(self, response=None, error=None):
        self.response = response
        self.error = error
        self.request = None
        self.beta = SimpleNamespace(
            messages=SimpleNamespace(create=self.create)
        )

    def create(self, **kwargs):
        self.request = kwargs
        if self.error:
            raise self.error
        return self.response


def install_anthropic(monkeypatch, client):
    module = SimpleNamespace(
        Anthropic=lambda **kwargs: client,
        AuthenticationError=type("AuthenticationError", (FakeAnthropicError,), {}),
        RateLimitError=type("RateLimitError", (FakeAnthropicError,), {}),
        BadRequestError=type("BadRequestError", (FakeAnthropicError,), {}),
        APIConnectionError=type("APIConnectionError", (FakeAnthropicError,), {}),
        APIStatusError=type("APIStatusError", (FakeAnthropicError,), {}),
    )
    monkeypatch.setitem(sys.modules, "anthropic", module)
    return module


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        (b"x", "ANTHROPIC_API_KEY"),
        (b"x" * (MAX_UPLOAD_BYTES + 1), "15 MB"),
    ],
    ids=["disabled", "oversized"],
)
def test_ai_scan_rejects_disabled_or_oversized_upload_before_client_creation(raw, message):
    api_key = "" if message == "ANTHROPIC_API_KEY" else "configured"
    with override_settings(ANTHROPIC_API_KEY=api_key):
        with pytest.raises(BillScanError, match=message):
            read_bill_with_ai(raw, "application/pdf")


def test_pdf_is_sent_as_base64_schema_request_and_returns_json(monkeypatch):
    data = {"is_bill": True, "bill_number": "B-12", "lines": []}
    client = FakeClient(response=SimpleNamespace(
        stop_reason="end_turn",
        content=[SimpleNamespace(type="text", text=json.dumps(data))],
    ))
    install_anthropic(monkeypatch, client)
    with override_settings(ANTHROPIC_API_KEY="configured", BILL_SCAN_MODEL="test-model"):
        result = read_bill_with_ai(b"pdf bytes", "application/pdf")

    block = client.request["messages"][0]["content"][0]
    assert result == data
    assert block["type"] == "document"
    assert block["source"]["media_type"] == "application/pdf"
    assert base64.b64decode(block["source"]["data"]) == b"pdf bytes"
    assert client.request["model"] == "test-model"
    assert client.request["output_config"]["format"]["type"] == "json_schema"


def test_image_scan_normalizes_image_and_translates_reader_errors(monkeypatch):
    client = FakeClient()
    anthropic = install_anthropic(monkeypatch, client)
    client.error = anthropic.APIConnectionError("offline")
    monkeypatch.setattr(
        "core.services.bill_scan._prepare_image",
        lambda raw: (b"normalized-jpeg", "image/jpeg"),
    )
    with override_settings(ANTHROPIC_API_KEY="configured", BILL_SCAN_MODEL="test-model"):
        with pytest.raises(BillScanError, match="internet connection"):
            read_bill_with_ai(b"photo bytes", "image/png")

    block = client.request["messages"][0]["content"][0]
    assert block["type"] == "image"
    assert base64.b64decode(block["source"]["data"]) == b"normalized-jpeg"


@pytest.mark.parametrize(
    ("stop_reason", "text", "expected"),
    [
        ("refusal", "", "could not process"),
        ("max_tokens", "", "too long"),
        ("end_turn", "not-json", "could not be read clearly"),
        ("end_turn", '{"is_bill": false}', "does not look like a bill"),
    ],
)
def test_ai_scan_reports_refusal_truncation_and_invalid_response(monkeypatch, stop_reason, text, expected):
    client = FakeClient(response=SimpleNamespace(
        stop_reason=stop_reason,
        content=[SimpleNamespace(type="text", text=text)],
    ))
    install_anthropic(monkeypatch, client)
    with override_settings(ANTHROPIC_API_KEY="configured", BILL_SCAN_MODEL="test-model"):
        with pytest.raises(BillScanError, match=expected):
            read_bill_with_ai(b"document", "application/pdf")
