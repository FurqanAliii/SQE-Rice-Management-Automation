from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest

from core.models import (
    Broker,
    Company,
    Customer,
    Mill,
    Payment,
    Product,
    Purchase,
    PurchaseExpense,
    PurchaseItem,
    Sale,
    SaleItem,
    SaleLot,
)


def create_sale(company, *, customer=None, broker=None, on_date=None, **overrides):
    values = {
        "company": company,
        "customer": customer,
        "customer_name": customer.customer_name if customer else "Walk-in",
        "broker": broker,
        "sale_date": on_date or date.today(),
        "invoice_no": f"INV-{Sale.objects.count() + 1}",
        "collect_from": Sale.COLLECT_FROM_CUSTOMER,
        "total_bags": 2,
        "total_quantity_kg": Decimal("100"),
        "taxable_amount": Decimal("3000"),
        "gst_amount": Decimal("0"),
        "total_amount": Decimal("3000"),
        "balance_amount": Decimal("3000"),
        "net_receivable": Decimal("3000"),
    }
    values.update(overrides)
    return Sale.objects.create(**values)


def add_sale_lot(sale, lot, *, bags=2, cost=Decimal("2000")):
    item = SaleItem.objects.create(
        sale=sale,
        product=lot.product,
        purchase_item=lot,
        bag_weight=lot.bag_weight,
        bag_count=bags,
        rate_per_kg=Decimal("30"),
        total_weight=Decimal(bags * lot.bag_weight),
        amount=Decimal("3000"),
        line_total=Decimal("3000"),
    )
    return SaleLot.objects.create(
        sale=sale,
        sale_item=item,
        purchase_item=lot,
        mill=lot.purchase.mill,
        bag_count=bags,
        total_kg=Decimal(bags * lot.bag_weight),
        buy_rate_per_kg=lot.purchase_price,
        cost_per_kg=Decimal("20"),
        cost_amount=cost,
    )


def test_dashboard_period_helpers_and_empty_onboarding(rice_stock):
    from core.services.dashboard import build_dashboard, period_range, period_choices

    today = date(2026, 1, 31)
    assert period_range("last_month", today)["start"] == date(2025, 12, 1)
    assert period_range("last_month", today)["end"] == date(2025, 12, 31)
    assert period_range("fy", date(2026, 2, 1))["start"] == date(2025, 4, 1)
    assert period_range("unknown", today)["key"] == "month"
    assert [choice["key"] for choice in period_choices()] == ["today", "month", "last_month", "fy"]

    company = Company.objects.create(
        company_name="Empty dashboard",
        owner_name="Owner",
        mobile="9876543220",
        subscription_start=date(2026, 1, 1),
        subscription_end=date(2026, 1, 31),
    )
    data = build_dashboard(company, "today", today)
    assert data["setup"] == {
        "mill": False, "purchase": False, "customer": False, "sale": False,
        "done": 0, "complete": False, "has_data": False,
    }
    assert "kpis" not in data


@pytest.mark.django_db
def test_dashboard_period_kpis_stock_rankings_trends_and_actions(rice_stock):
    from core.services.dashboard import (
        action_items,
        build_dashboard,
        period_kpis,
        setup_progress,
        stock_overview,
        top_customers,
        top_products,
        trends,
    )

    today = date.today()
    purchase, lot, company = rice_stock.purchase, rice_stock.lot, rice_stock.company
    purchase.purchase_date = today - timedelta(days=70)
    purchase.save(update_fields=["purchase_date"])
    purchase.taxable_amount = Decimal("50000")
    purchase.total_amount = Decimal("55000")
    purchase.cgst_amount = Decimal("2500")
    purchase.sgst_amount = Decimal("2500")
    purchase.save()
    lot.total_kg = Decimal("500")
    lot.taxable_amount = Decimal("50000")
    lot.save()
    slow_product = Product.objects.create(
        company=company, rice_name="Slow stock", hsn_code="10063090", gst_percent=5
    )
    PurchaseItem.objects.create(
        purchase=purchase,
        product=slow_product,
        bag_weight=50,
        bag_count=4,
        purchase_price=Decimal("100"),
        total_kg=Decimal("200"),
        taxable_amount=Decimal("20000"),
    )
    PurchaseExpense.objects.create(
        purchase=purchase, category=PurchaseExpense.TRANSPORT, amount=Decimal("500")
    )

    customer = Customer.objects.create(
        company=company, customer_name="Dashboard Buyer", mobile="9876543214",
        opening_balance=Decimal("200"),
    )
    sale = create_sale(
        company,
        customer=customer,
        on_date=today,
        total_bags=2,
        total_quantity_kg=Decimal("100"),
        taxable_amount=Decimal("3000"),
        total_amount=Decimal("3000"),
        gst_amount=Decimal("0"),
        advance_received=Decimal("500"),
        advance_mode="Cash",
        due_date=today - timedelta(days=2),
    )
    sale_lot = add_sale_lot(sale, lot)
    Payment.objects.create(
        company=company, related_type="sale", sale=sale, customer=customer,
        amount=Decimal("500"), payment_mode="UPI", payment_date=today,
    )
    Payment.objects.create(
        company=company, related_type="purchase", mill=rice_stock.mill,
        purchase=purchase, amount=Decimal("1000"), payment_mode="Cash", payment_date=today,
    )

    progress = setup_progress(company)
    assert progress["done"] == 4 and progress["complete"] and progress["has_data"]
    kpis = period_kpis(company, today, today)
    assert kpis["sales_count"] == 1
    assert kpis["purchases_count"] == 0
    assert kpis["received"] == Decimal("1000.00")
    assert kpis["sales_without_cost"] == 0
    wider_kpis = period_kpis(company, today - timedelta(days=70), today)
    assert wider_kpis["purchases_count"] == 1
    assert wider_kpis["input_gst"] == Decimal("5000.00")

    stock = stock_overview(company, today)
    assert stock["total_bags"] == 12
    assert stock["rows"][0]["status"] == "low"
    assert stock["low"]
    assert stock["slow"] and stock["slow"][0]["bags"] == 4

    ranked = top_customers(company, today, today, {customer.id: {"customer": customer, "due": Decimal("1")}})
    assert ranked[0]["name"] == customer.customer_name
    assert ranked[0]["due"] == Decimal("1")
    products = top_products(company, today, today)
    assert products[0]["bags"] == 2
    assert products[0]["profit"] == Decimal("1000.00")

    graph = trends(company, today)
    assert len(graph["months"]) == 6 and len(graph["days"]) == 14
    assert graph["has_months"] and graph["has_days"]
    actions = action_items(
        company,
        {"invoices": [{
            "sale": sale, "customer": customer, "due": Decimal("10"), "days_late": 2,
            "age": 20, "kind": "overdue", "late": True,
        }]},
        {"rows": []}, {"rows": []}, stock,
    )
    assert actions["collect"][0]["name"] == customer.customer_name
    assert "wa.me" in actions["collect"][0]["whatsapp_url"]
    assert actions["count"] >= 1
    assert sale_lot.cost_amount == Decimal("2000")

    dashboard = build_dashboard(company, "month", today)
    assert dashboard["setup"]["complete"]
    assert "pulse" in dashboard and "profit_tips" in dashboard


@pytest.mark.django_db
def test_dashboard_receivables_and_payables_include_direct_broker_loose_and_opening(rice_stock):
    from core.services.dashboard import broker_dues, mill_dues, receivables

    company = rice_stock.company
    today = date.today()
    customer = Customer.objects.create(
        company=company, customer_name="Direct", opening_balance=Decimal("300")
    )
    broker = Broker.objects.create(company=company, broker_name="Collecting broker")
    direct = create_sale(company, customer=customer, on_date=today - timedelta(days=80))
    broker_sale = create_sale(
        company,
        customer=customer,
        broker=broker,
        on_date=today - timedelta(days=10),
        collect_from=Sale.COLLECT_FROM_BROKER,
        net_receivable=Decimal("2500"),
    )
    loose = create_sale(company, on_date=today - timedelta(days=35), net_receivable=Decimal("700"))
    Payment.objects.create(
        company=company, related_type="sale", broker=broker, sale=broker_sale,
        amount=Decimal("500"), payment_mode="Cash", payment_date=today,
    )
    data = receivables(company, today)
    assert data["total_due"] == Decimal("6000.00")
    assert data["opening_due"] == Decimal("300.00")
    assert data["broker_due"] == Decimal("2000.00")
    assert {row["sale"].id for row in data["invoices"]} == {direct.id, broker_sale.id, loose.id}
    assert data["buckets"][3]["amount"] == Decimal("3300.00")

    mills = mill_dues(company)
    brokers = broker_dues(company)
    assert mills["total"] == Decimal("52500.00")
    assert brokers["rows"] == []


def test_dashboard_profit_math_and_inr_helpers():
    from core.services.dashboard import _profit_of, inr_text, reminder_message

    sale = SimpleNamespace(
        total_quantity_kg=Decimal("100"),
        loading_weight_kg=None,
        received_weight_kg=None,
        total_amount=Decimal("110"),
        taxable_amount=Decimal("100"),
        total_bags=2,
        broker_id=None,
        broker_commission_type="",
        broker_commission_rate=0,
        cash_discount_percent=0,
        other_deductions=0,
        transport_rate_per_ton=0,
        transport_paid_by_dealer=0,
        transport_paid_by_customer=0,
        freight_borne_by=Sale.FREIGHT_SEPARATE,
        lot_count=0,
        lot_cost=0,
        loading_charge=0,
        advance_received=0,
    )
    income, profit = _profit_of(sale)
    assert income == Decimal("100.00") and profit is None
    sale.lot_count, sale.lot_cost = 1, Decimal("60")
    assert _profit_of(sale)[1] == Decimal("40.00")
    assert inr_text(Decimal("-1234567")) == "-12,34,567"
    assert inr_text(Decimal("1234567.50")) == "12,34,567.50"
    assert inr_text(Decimal("1000")) == "1,000"


def test_insights_pulse_and_profit_tips_cover_empty_and_costed_paths(monkeypatch, rice_stock):
    from core.services import insights
    from core.services.trade_register import SETTLED

    today = date.today()
    monkeypatch.setattr(insights, "_rows", lambda *args: [])
    monkeypatch.setattr("core.services.sale_service.stock_lots", lambda *args: [])
    lights = insights.pulse(rice_stock.company, today, today, today)
    assert [light["tone"] for light in lights] == ["muted", "muted", "good", "muted"]
    assert insights.profit_tips(rice_stock.company, today, today, today) == []

    settled = {
        "profit": Decimal("12"), "net_receivable": Decimal("100"), "status": SETTLED,
        "unload_date": today - timedelta(days=5), "last_payment": today,
        "due": Decimal("0"),
    }
    monkeypatch.setattr(insights, "_rows", lambda *args: [settled])
    monkeypatch.setattr(
        "core.services.sale_service.stock_lots",
        lambda *args: [SimpleNamespace(bags_left=3, purchase=SimpleNamespace(purchase_date=today - timedelta(days=60)))],
    )
    populated = insights.pulse(rice_stock.company, today, today, today)
    assert populated[0]["tone"] == "good"
    assert populated[1]["value"] == "5 days"
    assert populated[3]["tone"] == "bad"


def test_insights_pulse_compares_periods_and_classifies_slow_collection(monkeypatch, rice_stock):
    from core.services import insights
    from core.services.trade_register import SETTLED

    today = date.today()
    current = [{
        "profit": Decimal("2"), "net_receivable": Decimal("100"), "status": "open",
        "due": Decimal("0"), "unload_date": None, "last_payment": None,
    }]
    previous = [{
        "profit": Decimal("1"), "net_receivable": Decimal("100"), "status": "open",
        "due": Decimal("0"), "unload_date": None, "last_payment": None,
    }]
    window = [
        {
            "profit": None, "net_receivable": Decimal("100"), "status": SETTLED,
            "due": Decimal("0"), "unload_date": today - timedelta(days=30),
            "last_payment": today - timedelta(days=5),
        },
        {
            "profit": None, "net_receivable": Decimal("100"), "status": "open",
            "due": Decimal("100"), "unload_date": today - timedelta(days=20),
            "last_payment": None,
        },
    ]
    calls = iter([current, previous, window])
    monkeypatch.setattr(insights, "_rows", lambda *args: next(calls))
    monkeypatch.setattr(
        "core.services.sale_service.stock_lots",
        lambda *args: [SimpleNamespace(
            bags_left=1,
            purchase=SimpleNamespace(purchase_date=today - timedelta(days=30)),
        )],
    )
    lights = insights.pulse(rice_stock.company, today, today, today)
    assert [light["tone"] for light in lights] == ["warn", "bad", "bad", "warn"]
    assert "Up from" in lights[0]["text"]


@pytest.mark.django_db
def test_insights_reminders_emit_unloading_account_and_mill_actions(monkeypatch, rice_stock):
    from core.services import insights
    from core.services.trade_register import ON_THE_WAY

    company, today = rice_stock.company, date.today()
    customer = Customer.objects.create(
        company=company, customer_name="Late buyer", mobile="9876543215"
    )
    broker = Broker.objects.create(
        company=company, broker_name="Late broker", mobile="9876543216"
    )
    late_customer_sale = create_sale(
        company, customer=customer, on_date=today - timedelta(days=35), invoice_no="LATE-C"
    )
    late_broker_sale = create_sale(
        company, customer=customer, broker=broker, on_date=today - timedelta(days=40),
        collect_from=Sale.COLLECT_FROM_BROKER, invoice_no="LATE-B",
    )
    on_way = create_sale(
        company, customer=customer, on_date=today - timedelta(days=12),
        vehicle_number="BR01AA0001", invoice_no="TRUCK",
    )
    rows = [
        {"sale": late_customer_sale, "due": Decimal("3000"), "status": "awaiting_payment"},
        {"sale": late_broker_sale, "due": Decimal("4000"), "status": "awaiting_payment"},
        {"sale": on_way, "due": Decimal("0"), "status": ON_THE_WAY},
    ]
    monkeypatch.setattr(insights, "_rows", lambda *args: rows)
    Payment.objects.create(
        company=company, related_type="purchase", mill=rice_stock.mill,
        amount=Decimal("5"), payment_mode="Cash", payment_date=today,
    )
    items = insights.reminders(
        company,
        today,
        {},
        {"rows": [{"mill": rice_stock.mill, "due": Decimal("100")}]},
    )
    assert len(items) == 4
    assert any("unloading not recorded" in item["title"] for item in items)
    customer_action = next(item for item in items if "Late buyer" in item["title"])
    broker_action = next(item for item in items if "Late broker" in item["title"])
    assert any(button["label"] == "WhatsApp" for button in customer_action["buttons"])
    assert customer_action["buttons"][0]["url"].startswith("/customers/")
    assert broker_action["buttons"][0]["url"].startswith("/brokers/")
    assert any("Last payment today" in item["detail"] for item in items)


def test_insights_profit_tips_include_losses_shortage_discount_and_freight(monkeypatch, rice_stock):
    from core.services import insights

    today = date.today()
    sale = SimpleNamespace(
        broker_id=None,
        customer_id=1,
        customer_name="Buyer",
        items=SimpleNamespace(exists=lambda: False, first=lambda: None),
    )
    row = {
        "sale": sale,
        "profit": Decimal("-20"),
        "party_value": Decimal("1000"),
        "weight_kg": Decimal("100"),
        "loss_kg": Decimal("1"),
        "sale_rate": Decimal("10"),
        "cash_discount": Decimal("10"),
        "commission": Decimal("0"),
        "freight_cost": Decimal("50"),
    }
    monkeypatch.setattr(insights, "_rows", lambda *args: [row])
    tips = insights.profit_tips(rice_stock.company, today, today, today)
    titles = [tip["title"] for tip in tips]
    assert any("made a loss" in title for title in titles)
    assert any("Shortage in transit" in title for title in titles)
    assert any("CD and brokerage" in title for title in titles)
    assert any("Freight cost" in title for title in titles)


@pytest.mark.django_db
def test_mill_report_builds_pdf_and_excel_for_statement_with_account_activity(rice_stock):
    from core.services.mill_report import build_excel, build_pdf, money, statement_context

    purchase, mill, company = rice_stock.purchase, rice_stock.mill, rice_stock.company
    purchase.purchaseitem_set.update(total_kg=Decimal("500"))
    purchase.purchase_ref = "PUR-100"
    purchase.save(update_fields=["purchase_ref"])
    mill.opening_balance = Decimal("1000")
    mill.owner_name = "Mill Owner"
    mill.save()
    Payment.objects.create(
        company=company, related_type="purchase", mill=mill, purchase=purchase,
        amount=Decimal("500"), payment_mode="UPI", payment_date=date.today(), notes="receipt",
    )
    Payment.objects.create(
        company=company, related_type="purchase", mill=mill,
        amount=Decimal("200"), payment_mode="", payment_date=date.today(), notes="on account",
    )

    assert money(Decimal("-1234567.5")) == "-12,34,567.50"
    context = statement_context(company, mill)
    assert context["total_bags"] == 10 and context["total_kg"] == Decimal("500")

    pdf = build_pdf(company, mill)
    assert pdf["Content-Type"] == "application/pdf"
    assert pdf["Content-Disposition"].startswith("inline; filename=")
    workbook = build_excel(company, mill)
    assert workbook["Content-Type"].startswith(
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    assert "attachment" in workbook["Content-Disposition"]


@pytest.mark.django_db
def test_mill_report_exports_empty_statement_without_payment_or_opening_balance():
    from core.services.mill_report import build_excel, build_pdf

    company = Company.objects.create(
        company_name="Empty export co",
        owner_name="Owner",
        mobile="9876543221",
        subscription_start=date(2026, 1, 1),
        subscription_end=date(2026, 1, 31),
    )
    mill = Mill.objects.create(company=company, mill_name="Empty mill", mobile="9876543222")
    assert build_pdf(company, mill).status_code == 200
    assert build_excel(company, mill).status_code == 200


@pytest.mark.django_db
def test_mill_ledger_reconciles_direct_overpayment_and_on_account_payment(rice_stock):
    from core.services.ledger import (
        mill_statement,
        paid_map_for_purchases,
        purchase_payment_status,
    )

    company, mill, purchase = rice_stock.company, rice_stock.mill, rice_stock.purchase
    mill.opening_balance = Decimal("20000")
    mill.save(update_fields=["opening_balance"])
    Payment.objects.create(
        company=company, related_type="purchase", mill=mill, purchase=purchase,
        amount=Decimal("60000"), payment_mode="Cheque", payment_date=date.today(),
    )
    Payment.objects.create(
        company=company, related_type="purchase", mill=mill,
        amount=Decimal("20000"), payment_mode="UPI", payment_date=date.today(),
    )

    statement = mill_statement(company, mill)
    row = statement["rows"][0]
    assert row["status"] == "paid"
    assert row["entered_against_bill"] == Decimal("60000")
    assert row["direct_paid"] == purchase.total_amount
    assert statement["opening_paid"] == Decimal("20000")
    assert statement["overpaid_on_bills"] == Decimal("7500")
    assert statement["total_due"] == 0
    assert statement["advance"] == Decimal("7500")
    assert len(statement["history"]) == 4
    assert paid_map_for_purchases(company, [purchase])[purchase.id]["status"] == "paid"
    assert purchase_payment_status(company, purchase)["due"] == 0
    assert paid_map_for_purchases(company, []) == {}


@pytest.mark.django_db
def test_customer_ledger_status_map_and_broker_commission_history(rice_stock):
    from core.services.customer_ledger import (
        broker_statement,
        customer_balances,
        customer_statement,
        sale_payment_status,
        status_map_for_sales,
    )

    company = rice_stock.company
    customer = Customer.objects.create(
        company=company, customer_name="Ledger Buyer", opening_balance=Decimal("100")
    )
    broker = Broker.objects.create(
        company=company, broker_name="Commission Broker", opening_balance=Decimal("25")
    )
    direct = create_sale(
        company, customer=customer, on_date=date.today() - timedelta(days=20),
        advance_received=Decimal("200"), advance_mode="", total_amount=Decimal("1000"),
        net_receivable=Decimal("1000"),
    )
    broker_sale = create_sale(
        company, customer=customer, broker=broker, invoice_no="BROKER-LEDGER",
        broker_commission=Decimal("50"), collect_from=Sale.COLLECT_FROM_CUSTOMER,
        total_amount=Decimal("1000"), net_receivable=Decimal("1000"),
    )
    payment = Payment.objects.create(
        company=company, related_type="sale", customer=customer, sale=direct,
        amount=Decimal("100"), payment_mode="", payment_date=date.today(),
    )
    commission_payment = Payment.objects.create(
        company=company, related_type="broker", broker=broker,
        amount=Decimal("10"), payment_mode="", payment_date=date.today(),
    )

    statement = customer_statement(company, customer)
    assert statement["rows"][0]["status"] == "partial"
    assert customer_balances(company, [customer])[customer.id] == statement["total_due"]
    assert sale_payment_status(company, direct)["paid"] == Decimal("300")
    assert status_map_for_sales(company, [direct, broker_sale]).keys() == {direct.id, broker_sale.id}

    broker_data = broker_statement(company, broker)
    assert broker_data["earned"] == Decimal("50")
    assert broker_data["paid"] == Decimal("10")
    assert broker_data["owed"] == Decimal("65")
    assert broker_data["history"][-1]["payment"] == commission_payment
    assert payment in statement["payments"]


def test_trade_register_aggregation_and_purchase_line_grouping(rice_stock):
    from core.services.trade_register import (
        AWAITING,
        ON_THE_WAY,
        SETTLED,
        _purchase_lines,
        group_summary,
        register_totals,
    )

    lots = [
        SimpleNamespace(mill=rice_stock.mill, buy_rate_per_kg=Decimal("10"), bag_count=2),
        SimpleNamespace(mill=rice_stock.mill, buy_rate_per_kg=Decimal("10"), bag_count=3),
        SimpleNamespace(mill=rice_stock.mill, buy_rate_per_kg=Decimal("12"), bag_count=1),
    ]
    assert _purchase_lines(lots) == [
        (rice_stock.mill.mill_name, Decimal("10"), 5),
        (rice_stock.mill.mill_name, Decimal("12"), 1),
    ]
    sale = SimpleNamespace(broker_id=None, broker=None, customer_id=None, customer_name="Direct")
    rows = [
        {
            "sale": sale, "status": SETTLED, "payment_status": "paid", "profit": Decimal("-5"),
            "profit_earned": Decimal("-5"), "profit_pending": Decimal("0"), "total_cost": Decimal("10"),
            "net_receivable": Decimal("5"), "received": Decimal("5"), "due": Decimal("0"),
            "weight_kg": Decimal("2"), "bags": 1, "loss_kg": Decimal("1"), "cash_discount": 0,
            "commission": 0,
        },
        {
            "sale": sale, "status": AWAITING, "payment_status": "due", "profit": None,
            "profit_earned": None, "profit_pending": None, "total_cost": None, "net_receivable": 0,
            "received": 0, "due": 0, "weight_kg": 0, "bags": 0, "loss_kg": None,
            "cash_discount": 0, "commission": 0,
        },
        {
            "sale": sale, "status": ON_THE_WAY, "payment_status": "partial", "profit": Decimal("10"),
            "profit_earned": Decimal("5"), "profit_pending": Decimal("5"), "total_cost": Decimal("20"),
            "net_receivable": Decimal("30"), "received": Decimal("10"), "due": Decimal("20"),
            "weight_kg": Decimal("3"), "bags": 2, "loss_kg": 0, "cash_discount": 0,
            "commission": 0,
        },
    ]
    totals = register_totals(rows)
    assert totals["trucks"] == 3 and totals["no_cost"] == 1
    assert totals["loss_total"] == Decimal("5.00")
    assert totals["on_the_way"] == 1
    grouped = group_summary(rows, "customer")
    assert grouped[0]["name"] == "Direct" and grouped[0]["trucks"] == 3
    assert grouped[0]["losses"] == 1


@pytest.mark.django_db
def test_party_report_period_slicing_and_excel_pdf_exports_for_customer_and_broker(rice_stock):
    from core.services.party_reports import (
        _slice,
        broker_report,
        customer_report,
        parse_period,
        report_excel,
        report_pdf,
    )

    company = rice_stock.company
    today = date.today()
    customer = Customer.objects.create(
        company=company, customer_name="Buyer / One", opening_balance=Decimal("100")
    )
    broker = Broker.objects.create(
        company=company,
        broker_name="Agent One",
        opening_balance=Decimal("50"),
    )
    direct_sale = create_sale(
        company,
        customer=customer,
        broker=broker,
        on_date=today,
        broker_commission=Decimal("20"),
        broker_commission_type=Broker.PER_KG,
        broker_commission_rate=Decimal("0.20"),
        broker_paid_by=Sale.BROKER_PAID_BY_US,
    )
    collected_sale = create_sale(
        company,
        customer=customer,
        broker=broker,
        on_date=today,
        invoice_no="BROKER-COLLECTED",
        collect_from=Sale.COLLECT_FROM_BROKER,
        broker_paid_by=Sale.BROKER_PAID_BY_CUSTOMER,
        broker_commission=Decimal("10"),
    )

    start, end, label = parse_period({"month": today.strftime("%Y-%m")}, today)
    assert start.day == 1 and end.month == today.month
    opening, selected, closing = _slice(
        [
            {"date": None, "balance": Decimal("100")},
            {"date": today - timedelta(days=1), "balance": Decimal("120")},
            {"date": today, "balance": Decimal("80")},
            {"date": today + timedelta(days=1), "balance": Decimal("999")},
        ],
        today,
        today,
    )
    assert (opening, len(selected), closing) == (Decimal("120"), 1, Decimal("80"))

    customer_data = customer_report(company, customer, start, end)
    broker_data = broker_report(company, broker, start, end)
    assert customer_data["kind"] == "customer"
    assert len(customer_data["invoices"]) == 1
    assert len(customer_data["broker_sales"]) == 1
    assert len(broker_data["trucks"]) == 2
    assert broker_data["commission_entries"]
    assert report_excel(company, customer_data, label, internal=True)["Content-Disposition"].endswith("_internal.xlsx\"")
    assert report_excel(company, broker_data, label)["Content-Disposition"].endswith(".xlsx\"")
    customer_pdf = report_pdf(company, customer_data, label, internal=True)
    broker_pdf = report_pdf(company, broker_data, label)
    assert customer_pdf["Content-Type"] == broker_pdf["Content-Type"] == "application/pdf"
    assert "_internal.pdf" in customer_pdf["Content-Disposition"]
    assert "broker_Agent_One" in broker_pdf["Content-Disposition"]


@pytest.mark.django_db
def test_register_rows_and_sale_invoice_lines_merge_only_equivalent_lines(rice_stock):
    from core.services.sale_service import amount_in_words, invoice_lines, save_sale
    from core.services.trade_register import ON_THE_WAY, register_rows

    company, lot = rice_stock.company, rice_stock.lot
    customer = Customer.objects.create(company=company, customer_name="Line buyer")
    sale = create_sale(
        company,
        customer=customer,
        total_bags=5,
        total_quantity_kg=Decimal("250"),
        taxable_amount=Decimal("7500"),
        total_amount=Decimal("7500"),
        net_receivable=Decimal("7500"),
    )
    SaleItem.objects.create(
        sale=sale, product=lot.product, bag_weight=50, bag_count=2, rate_per_kg=30,
        gst_percent=0, total_weight=100, amount=3000, line_total=3000,
    )
    SaleItem.objects.create(
        sale=sale, product=lot.product, bag_weight=50, bag_count=3, rate_per_kg=30,
        gst_percent=0, total_weight=150, amount=4500, line_total=4500,
    )
    SaleItem.objects.create(
        sale=sale, product=lot.product, bag_weight=25, bag_count=1, rate_per_kg=30,
        gst_percent=0, total_weight=25, amount=750, line_total=750,
    )
    lines = invoice_lines(sale)
    assert [line.bag_count for line in lines] == [5, 1]
    assert amount_in_words(Decimal("875")) == "Rupees Eight Hundred And Seventy-Five Only"
    row, = register_rows(company, Sale.objects.filter(pk=sale.pk))
    assert row["status"] == ON_THE_WAY
    assert row["profit"] is None

    sale.tax_type = Sale.NO_TAX
    sale.save()
    replacement = SaleItem(
        product=lot.product, bag_weight=50, bag_count=1, rate_per_kg=Decimal("35"),
        gst_percent=5,
    )
    saved = save_sale(sale, [replacement], company)
    assert saved.pk == sale.pk
    assert saved.items.count() == 1
    assert saved.lots.count() == 1
    assert saved.total_bags == 1
    assert saved.gst_amount == 0


def test_costing_handles_zero_goods_and_zero_quantity_lines():
    from core.services.costing import line_costing

    item = SimpleNamespace(
        taxable_amount=0,
        total_kg=0,
        product=SimpleNamespace(rice_name="Empty"),
        bag_count=0,
        purchase_price=Decimal("10"),
        bag_weight=50,
    )
    purchase = SimpleNamespace(
        taxable_amount=0,
        freight_charge=0,
        labour_charge=0,
        own_expense_total=0,
        company=SimpleNamespace(default_margin_percent=8),
        purchaseitem_set=SimpleNamespace(select_related=lambda *args: [item]),
    )
    rows = line_costing(purchase)
    assert rows[0]["share_of_expenses"] == Decimal("0.00")
    assert rows[0]["cost_per_kg"] == Decimal("0.00")
    assert rows[0]["suggested_per_bag"] == Decimal("0.00")
