import base64
import io
import json
import sys
from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from django.test import RequestFactory, override_settings

from core.function import sale_invoice_pdf as pdf
from core.models import Broker, Customer, Mill, Product, Sale, SaleItem
from core.services import bill_scan
from core.services.bill_scan import BillScanError


class FakeUpload:
    def __init__(self, content):
        self.content = content

    def open(self, _mode):
        return io.BytesIO(self.content)


class FakeAnthropicError(Exception):
    pass


class FakeAnthropicClient:
    def __init__(self, response=None, error=None):
        self.response = response
        self.error = error
        self.beta = SimpleNamespace(
            messages=SimpleNamespace(create=self.create),
        )

    def create(self, **_kwargs):
        if self.error:
            raise self.error
        return self.response


def install_anthropic(monkeypatch, client):
    module = SimpleNamespace(
        Anthropic=lambda **_kwargs: client,
        AuthenticationError=type("AuthenticationError", (FakeAnthropicError,), {}),
        RateLimitError=type("RateLimitError", (FakeAnthropicError,), {}),
        BadRequestError=type("BadRequestError", (FakeAnthropicError,), {}),
        APIConnectionError=type("APIConnectionError", (FakeAnthropicError,), {}),
        APIStatusError=type("APIStatusError", (FakeAnthropicError,), {}),
    )
    monkeypatch.setitem(sys.modules, "anthropic", module)
    return module


def make_sale(company, *, customer=None, **overrides):
    values = {
        "company": company,
        "customer": customer,
        "customer_name": customer.customer_name if customer else "Walk-in Party",
        "customer_gst": customer.gst_number if customer else "",
        "billing_address": "Main Road" if customer else "",
        "shipping_address": "",
        "place_of_supply": "Bihar",
        "invoice_no": "SAL-COVER-1",
        "sale_date": date(2026, 12, 3),
        "due_date": date(2026, 12, 10),
        "vehicle_number": "",
        "driver_name": "",
        "driver_mobile": "",
        "transporter_name": "",
        "freight_borne_by": Sale.FREIGHT_US,
        "tax_type": Sale.CGST_SGST,
        "total_bags": 2,
        "total_quantity_kg": Decimal("100"),
        "taxable_amount": Decimal("5000"),
        "gst_percent": Decimal("5"),
        "cgst_amount": Decimal("125"),
        "sgst_amount": Decimal("125"),
        "igst_amount": Decimal("0"),
        "gst_amount": Decimal("250"),
        "round_off": Decimal("0"),
        "total_amount": Decimal("5250"),
        "balance_amount": Decimal("5250"),
        "net_receivable": Decimal("5250"),
        "advance_received": Decimal("0"),
        "transport_rate_per_ton": Decimal("0"),
        "transport_charge": Decimal("0"),
        "transport_paid_by_dealer": Decimal("0"),
        "transport_paid_by_customer": Decimal("0"),
        "loading_charge": Decimal("0"),
        "received_weight_kg": None,
        "unload_date": None,
        "cash_discount_percent": Decimal("0"),
        "cash_discount_amount": Decimal("0"),
        "broker_commission_type": "",
        "broker_commission_rate": Decimal("0"),
        "broker_commission": Decimal("0"),
        "broker_paid_by": Sale.BROKER_PAID_BY_US,
        "collect_from": Sale.COLLECT_FROM_CUSTOMER,
        "other_deductions": Decimal("0"),
        "other_deductions_note": "",
        "notes": "",
    }
    values.update(overrides)
    return Sale.objects.create(**values)


def add_sale_item(sale, product, *, bags=2, weight=50, rate="50", gst="5"):
    item = SaleItem(
        sale=sale,
        product=product,
        bag_count=bags,
        bag_weight=weight,
        rate_per_kg=Decimal(rate),
        gst_percent=Decimal(gst),
    )
    item.compute()
    item.save()
    return item


def test_pdf_formatting_helpers_cover_optional_values_and_failures(monkeypatch):
    assert pdf._rs(Decimal("-1234567.8")) == "-12,34,567.80"
    assert pdf._rs(None) == "0.00"
    assert pdf._with_state_code("Bihar", "10ABCDE1234F1Z5") == "Bihar (10)"
    assert pdf._with_state_code("", "XXABCDE1234F1Z5") == "-"
    assert pdf._p("<&\nnext", pdf._styles()["base"]).text == "&lt;&amp;<br/>next"
    assert pdf._rich("<b>trusted</b>", pdf._styles()["base"]).text == "<b>trusted</b>"

    qr, caption = pdf._qr_image(
        SimpleNamespace(upi_id=""), SimpleNamespace(
            invoice_no="I-1", sale_date=date(2026, 12, 4), customer_name="A", total_amount=Decimal("3"),
        ), Decimal("2"),
    )
    assert qr is not None
    assert caption == "Invoice details"
    monkeypatch.setattr(pdf.qrcode, "QRCode", lambda **_kwargs: (_ for _ in ()).throw(RuntimeError("bad qr")))
    assert pdf._qr_image(
        SimpleNamespace(upi_id="payer@example", company_name="Rice Traders"),
        SimpleNamespace(invoice_no="I-2"),
        Decimal("4"),
    ) == (None, "")

    monkeypatch.setattr(
        "core.services.sale_service.settlement",
        lambda _sale: {
            "freight_total": Decimal("0"),
            "freight_paid_by_us": Decimal("0"),
            "dispatched_kg": Decimal("0"),
        },
    )
    assert pdf._transport_box(SimpleNamespace(
        transport_rate_per_ton=0, transport_charge=0, transport_paid_by_dealer=0,
        transport_paid_by_customer=0, vehicle_number="",
    ), pdf._styles()) is None


def test_logo_loader_accepts_image_and_swallows_unreadable_logo():
    from PIL import Image

    image_data = io.BytesIO()
    Image.new("RGB", (4, 2), "white").save(image_data, format="PNG")
    logo = pdf._logo(SimpleNamespace(logo=FakeUpload(image_data.getvalue())))
    assert logo is not None
    assert pdf._logo(SimpleNamespace(logo=None)) is None
    assert pdf._logo(SimpleNamespace(logo=FakeUpload(b"not an image"))) is None


def test_transport_box_includes_payer_specific_details(monkeypatch):
    monkeypatch.setattr(
        "core.services.sale_service.settlement",
        lambda _sale: {
            "freight_total": Decimal("1200"),
            "freight_paid_by_us": Decimal("300"),
            "dispatched_kg": Decimal("1200"),
        },
    )
    base = {
        "transport_charge": Decimal("1200"),
        "transport_paid_by_dealer": Decimal("300"),
        "transport_paid_by_customer": Decimal("0"),
        "transport_rate_per_ton": Decimal("1000"),
        "total_quantity_kg": Decimal("1200"),
        "loading_weight_kg": Decimal("1200"),
        "vehicle_number": "BR01AB1234",
        "driver_name": "Raju",
        "driver_mobile": "9876543210",
        "transporter_name": "Fast Freight",
    }
    for freight_borne_by in (Sale.FREIGHT_US, Sale.FREIGHT_CUSTOMER, Sale.FREIGHT_SEPARATE):
        sale = SimpleNamespace(**base, freight_borne_by=freight_borne_by)
        assert pdf._transport_box(sale, pdf._styles()) is not None

    no_freight_with_vehicle = SimpleNamespace(
        **{**base, "transport_charge": 0, "transport_paid_by_dealer": 0,
           "transport_rate_per_ton": 0, "vehicle_number": "BR01AB1234"},
        freight_borne_by=Sale.FREIGHT_SEPARATE,
    )
    assert pdf._transport_box(no_freight_with_vehicle, pdf._styles()) is not None


@pytest.mark.django_db
def test_invoice_and_statement_builders_render_full_and_sparse_records(rice_stock, monkeypatch):
    from PIL import Image

    company = rice_stock.company
    company.address = "Mill Road"
    company.city = "Patna"
    company.state = "Bihar"
    company.pincode = "800001"
    company.gst_number = "10ABCDE1234F1Z5"
    company.pan_number = "ABCDE1234F"
    company.bank_account_name = "Rice Traders"
    company.bank_account_no = "123456"
    company.bank_name = "State Bank"
    company.bank_branch = "Patna"
    company.bank_ifsc = "SBIN0000001"
    company.upi_id = "rice@example"
    company.invoice_terms = "Keep dry\n\nNo returns"
    logo_data = io.BytesIO()
    Image.new("RGB", (4, 2), "white").save(logo_data, format="PNG")
    company.logo = FakeUpload(logo_data.getvalue())
    customer = Customer.objects.create(
        company=company,
        customer_name="Ram Traders",
        mobile="9876543210",
        gst_number="10ABCDE1234F1Z5",
    )
    broker = Broker.objects.create(company=company, broker_name="Mohan")
    sale = make_sale(
        company,
        customer=customer,
        broker=broker,
        customer_gst="10ABCDE1234F1Z5",
        place_of_supply="Bihar",
        invoice_no="RICE-2026-1",
        freight_borne_by=Sale.FREIGHT_US,
        transport_rate_per_ton=Decimal("1000"),
        transport_paid_by_dealer=Decimal("50"),
        transport_paid_by_customer=Decimal("70"),
        vehicle_number="BR01AB1234",
        driver_name="Raju",
        driver_mobile="9876543210",
        transporter_name="Fast Freight",
        round_off=Decimal("0.25"),
        total_amount=Decimal("5250"),
        net_receivable=Decimal("5180"),
        received_weight_kg=Decimal("90"),
        unload_date=date(2026, 12, 4),
        cash_discount_percent=Decimal("1"),
        broker_commission_type=Broker.PER_KG,
        broker_commission_rate=Decimal("0.10"),
        broker_paid_by=Sale.BROKER_PAID_BY_CUSTOMER,
        other_deductions=Decimal("20"),
        other_deductions_note="Damaged bags",
        notes="Call before delivery",
    )
    add_sale_item(sale, rice_stock.product)
    add_sale_item(sale, rice_stock.product)

    invoice = pdf.build_invoice_pdf(company, sale)
    statement = pdf.build_statement_pdf(company, sale)
    assert invoice.startswith(b"%PDF")
    assert statement.startswith(b"%PDF")

    sparse = make_sale(
        company,
        customer=None,
        invoice_no="RICE-EMPTY",
        total_bags=0,
        total_quantity_kg=Decimal("0"),
        gst_percent=Decimal("0"),
        cgst_amount=Decimal("0"),
        sgst_amount=Decimal("0"),
        igst_amount=Decimal("5"),
        gst_amount=Decimal("5"),
        round_off=Decimal("0"),
        total_amount=Decimal("105"),
        net_receivable=Decimal("0"),
        balance_amount=Decimal("105"),
        due_date=None,
        place_of_supply="",
        notes="",
        taxable_amount=Decimal("100"),
        tax_type=Sale.IGST,
        freight_borne_by=Sale.FREIGHT_CUSTOMER,
        transport_paid_by_dealer=Decimal("40"),
    )
    company.logo = None
    company.upi_id = ""
    company.bank_account_no = company.bank_name = company.bank_ifsc = ""
    company.bank_branch = company.bank_account_name = ""
    company.invoice_terms = ""
    monkeypatch.setattr(
        pdf.qrcode,
        "QRCode",
        lambda **_kwargs: (_ for _ in ()).throw(RuntimeError("QR unavailable")),
    )
    assert pdf.build_invoice_pdf(company, sparse).startswith(b"%PDF")
    assert pdf.build_statement_pdf(company, sparse).startswith(b"%PDF")


@pytest.mark.django_db
def test_pdf_response_views_choose_inline_and_download_headers(rice_stock, monkeypatch):
    company = rice_stock.company
    sale = make_sale(company, invoice_no="PDF-VIEW")
    monkeypatch.setattr(pdf, "company_of", lambda _request: company)
    monkeypatch.setattr(pdf, "tenant_object_or_404", lambda _qs, _request, _id: sale)

    factory = RequestFactory()
    for view, expected_name, query in (
        (pdf.sale_invoice_pdf, "Invoice_PDF-VIEW.pdf", ""),
        (pdf.sale_invoice_pdf, "Invoice_PDF-VIEW.pdf", "?download=1"),
        (pdf.sale_statement_pdf, "Settlement_PDF-VIEW.pdf", ""),
        (pdf.sale_statement_pdf, "Settlement_PDF-VIEW.pdf", "?download=1"),
    ):
        request = factory.get("/document.pdf" + query)
        request.user = SimpleNamespace(is_authenticated=True)
        response = view(request, sale.id)
        disposition = "attachment" if query else "inline"
        assert response["Content-Disposition"] == f'{disposition}; filename="{expected_name}"'
        assert response["Content-Type"] == "application/pdf"
        assert response.content.startswith(b"%PDF")


def make_jwt(payload):
    encoded = base64.urlsafe_b64encode(json.dumps(payload).encode()).decode().rstrip("=")
    return "header." + encoded + ".signature"


def test_bill_qr_parsing_handles_jwt_upi_text_and_invalid_content():
    jwt = make_jwt({
        "data": {
            "SellerGstin": "27ABCDE1234F1Z5",
            "BuyerGstin": "10ABCDE1234F1Z5",
            "DocNo": "INV-8",
            "DocTyp": "INV",
            "DocDt": "04/12/2026",
            "TotInvVal": "4,500.50",
            "ItemCnt": 2,
            "MainHsnCode": 10063010,
            "Irn": "ref-1",
        },
    })
    parsed = bill_scan.parse_qr(jwt)
    assert parsed["kind"] == "einvoice"
    assert parsed["seller_state"] == "Maharashtra"
    assert parsed["bill_date"] == "2026-12-04"
    assert parsed["grand_total"] == "4500.50"
    assert parsed["bill_number"] == "INV-8"

    nested = make_jwt({"data": json.dumps({"DocNo": "NESTED", "DocDt": "2026-12-04"})})
    assert bill_scan.parse_qr(nested)["bill_number"] == "NESTED"
    assert bill_scan.parse_qr("") is None
    assert bill_scan.parse_qr("upi://pay?pa=shop%40bank&pn=Rice%20Mill&am=1200&tn=Bill%201") == {
        "kind": "upi", "upi_id": "shop@bank", "payee_name": "Rice Mill",
        "grand_total": "1200", "note": "Bill 1",
    }
    assert bill_scan.parse_qr("upi://pay?am=bad")["grand_total"] == ""
    assert bill_scan.parse_qr("bad.jwt." + "x" * 50)["kind"] == "text"
    assert bill_scan.parse_qr("seller 10ABCDE1234F1Z5")["seller_gstin"] == "10ABCDE1234F1Z5"
    assert bill_scan.parse_qr("a" * 600)["text"] == "a" * 500
    assert bill_scan.parse_qr("header." + ("!" * 60) + ".signature")["kind"] == "text"


def test_bill_scan_numeric_date_state_and_image_helpers():
    assert bill_scan._dec(None) is None
    assert bill_scan._dec("") is None
    assert bill_scan._dec(" 1,234.50 ") == Decimal("1234.50")
    assert bill_scan._dec("not a number") is None
    assert bill_scan.state_from_gstin("10ABCDE1234F1Z5") == "Bihar"
    assert bill_scan.state_from_gstin("") == ""
    assert bill_scan._parse_doc_date("04/12/2026") == date(2026, 12, 4)
    assert bill_scan._parse_doc_date("04-12-2026") == date(2026, 12, 4)
    assert bill_scan._parse_doc_date("2026-12-04") == date(2026, 12, 4)
    assert bill_scan._parse_doc_date(None) is None

    from PIL import Image

    source = io.BytesIO()
    Image.new("RGB", (12, 8), "blue").save(source, format="PNG")
    normalized, media_type = bill_scan._prepare_image(source.getvalue())
    assert media_type == "image/jpeg"
    assert normalized.startswith(b"\xff\xd8")
    with pytest.raises(BillScanError, match="format cannot be read"):
        bill_scan._prepare_image(b"not an image")


@pytest.mark.parametrize(
    ("error_name", "message"),
    [
        ("AuthenticationError", "not valid"),
        ("RateLimitError", "Try again in a minute"),
        ("BadRequestError", "clearer photo"),
        ("APIStatusError", "reader is busy"),
    ],
)
def test_ai_scan_translates_remaining_anthropic_errors(monkeypatch, error_name, message):
    client = FakeAnthropicClient()
    anthropic = install_anthropic(monkeypatch, client)
    client.error = getattr(anthropic, error_name)("service error")
    with override_settings(ANTHROPIC_API_KEY="configured", BILL_SCAN_MODEL="test-model"):
        with pytest.raises(BillScanError, match=message):
            bill_scan.read_bill_with_ai(b"pdf", "application/pdf")


@pytest.mark.django_db
def test_build_draft_combines_sources_matches_records_and_warns(rice_stock):
    company = rice_stock.company
    company.state = "Bihar"
    company.gst_number = "10ABCDE1234F1Z5"
    company.save(update_fields=["state", "gst_number"])
    rice_stock.mill.gst_number = "27ABCDE1234F1Z5"
    rice_stock.mill.save(update_fields=["gst_number"])
    word_product = Product.objects.create(
        company=company,
        rice_name="Sona Masoori",
        hsn_code="10063020",
        gst_percent=5,
    )
    ai = {
        "supplier": {
            "name": "Test Rice Mill Pvt Ltd",
            "gstin": "27ABCDE1234F1Z5",
            "mobile": "9999999999",
            "address": "Mill Road",
            "city": "Patna",
            "state": "Maharashtra",
        },
        "buyer_gstin": "22ABCDE1234F1Z5",
        "bill_number": "AI-1",
        "bill_date": (date.today() + timedelta(days=1)).isoformat(),
        "tax_type": "none",
        "grand_total": "5000",
        "warnings": ["Check handwritten total"],
        "lines": [
            {
                "description": "Premium Basmati rice",
                "hsn": "10063010",
                "bag_weight_kg": 50,
                "bag_count": None,
                "quantity_kg": 250,
                "rate_per_kg": 0,
                "gst_percent": 5,
                "amount": 5000,
            },
            {
                "description": "Sona quality Masoori",
                "hsn": "10063020",
                "bag_weight_kg": 50,
                "bag_count": 1.5,
                "quantity_kg": None,
                "rate_per_kg": None,
                "gst_percent": 5,
                "amount": None,
            },
            {
                "description": "Unlisted rice",
                "hsn": "unknown",
                "bag_weight_kg": None,
                "bag_count": 2,
                "quantity_kg": 100,
                "rate_per_kg": None,
                "gst_percent": 0,
                "amount": None,
            },
        ],
        "discount": "bad",
        "freight": None,
        "labour": "5",
    }
    draft = bill_scan.build_draft(
        company,
        qr={
            "kind": "upi",
            "seller_gstin": "27ABCDE1234F1Z5",
            "bill_number": "QR-1",
            "grand_total": "5100",
            "payee_name": "QR Mill",
            "buyer_gstin": "22ABCDE1234F1Z5",
        },
        ai=ai,
        bill_file="bill.pdf",
    )
    assert draft["source"] == "qr+ai"
    assert draft["mill_id"] == rice_stock.mill.id
    assert draft["bill_number"] == "QR-1"
    assert draft["bill_date"] == ""
    assert draft["tax_type"] == "none"
    assert draft["grand_total"] == "5100"
    assert draft["lines"][0]["product_id"] == rice_stock.product.id
    assert draft["lines"][0]["bag_count"] == 5
    assert draft["lines"][0]["rate"] == "20.00"
    assert draft["lines"][0]["gst_percent"] == "0"
    assert draft["lines"][1]["product_id"] == word_product.id
    assert draft["lines"][2]["bag_weight"] == 50
    assert any("future" in warning for warning in draft["warnings"])
    assert any("not your GSTIN" in warning for warning in draft["warnings"])
    assert any("not a whole number" in warning for warning in draft["warnings"])
    assert draft["discount"] == ""
    assert draft["freight"] == ""
    assert draft["labour"] == "5.00"
    assert draft["bill_file"] == "bill.pdf"


@pytest.mark.django_db
def test_build_draft_einvoice_placeholder_defaults_and_manual_source(rice_stock):
    company = rice_stock.company
    company.state = "Bihar"
    company.save(update_fields=["state"])
    draft = bill_scan.build_draft(
        company,
        qr={
            "kind": "einvoice",
            "seller_gstin": "27ABCDE1234F1Z5",
            "buyer_gstin": "10ABCDE1234F1Z5",
            "bill_number": "GST-1",
            "bill_date": date.today().isoformat(),
            "main_hsn": rice_stock.product.hsn_code,
            "item_count": 1,
            "irn": "irn-1",
        },
    )
    assert draft["source"] == "qr"
    assert draft["tax_type"] == "igst"
    assert draft["lines"][0]["product_name"] == rice_stock.product.rice_name
    assert draft["lines"][0]["gst_percent"] == str(rice_stock.product.gst_percent)
    assert draft["bill_date"] == date.today().isoformat()
    assert draft["irn"] == "irn-1"

    manual = bill_scan.build_draft(
        company,
        ai={
            "supplier": {"name": "Unmatched Mill", "gstin": "not-valid"},
            "bill_date": "bad-date",
            "lines": [{"description": "unknown rice"}],
        },
    )
    assert manual["source"] == "ai"
    assert manual["supplier"]["gstin"] == ""
    assert manual["bill_date"] == ""
    assert manual["lines"][0]["product_id"] is None
    assert manual["tax_type"] == "cgst_sgst"
    assert any("does not look valid" in warning for warning in manual["warnings"])

    empty = bill_scan.build_draft(company)
    assert empty["source"] == "manual"
    assert empty["tax_type"] == "cgst_sgst"
    assert empty["supplier"]["state"] == ""


@pytest.mark.django_db
def test_match_helpers_cover_name_fallback_and_inactive_product_filter(rice_stock):
    company = rice_stock.company
    Mill.objects.create(company=company, mill_name="Sona Rice Mill", mobile="1234567890")
    inactive = Product.objects.create(
        company=company,
        rice_name="Inactive Sona",
        hsn_code="999",
        gst_percent=5,
        is_active=False,
    )
    assert bill_scan._match_mill(company, "", "Sona Rice Mill Pvt Ltd").mill_name == "Sona Rice Mill"
    assert bill_scan._match_mill(company, "", "no match") is None
    assert bill_scan._match_mill(company, "", "Test Rice Mill").mill_name == "Test Rice Mill"
    Mill.objects.create(company=company, mill_name="Mill", mobile="1234567891")
    assert bill_scan._match_mill(company, "", "A fresh Rice Mill supplier").mill_name == "Mill"
    assert bill_scan._match_product(company, "premium Basmati", "") == rice_stock.product
    assert bill_scan._match_product(company, "unknown rice", "") is None
    assert inactive.is_active is False
    assert bill_scan._match_product(company, "inactive sona", "") is None
