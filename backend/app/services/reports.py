"""Monthly business reports from stored orders. Paid revenue is treated as profit for now."""

from __future__ import annotations

import re
from datetime import datetime, timezone

from sqlalchemy import case, distinct, func, select
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.models.tables import Business, Customer, Order
from app.services.common import month_end_exclusive, month_key, month_label, month_start


_MONTH = re.compile(r"^(\d{4})-(\d{2})$")


def parse_month(value: str) -> datetime:
    match = _MONTH.fullmatch((value or "").strip())
    if match is None:
        raise AppError("invalid_month", "Use a month like 2026-11.", 400)
    year = int(match.group(1))
    month = int(match.group(2))
    if month < 1 or month > 12 or year < 1970 or year > 2100:
        raise AppError("invalid_month", "Use a month like 2026-11.", 400)
    return datetime(year, month, 1, tzinfo=timezone.utc)


def list_report_months(db: Session) -> list[dict]:
    current = month_start()
    rows = db.scalars(select(Order.created_at).order_by(Order.created_at.asc())).all()
    seen: dict[str, datetime] = {month_key(current): current}
    for created in rows:
        start = month_start(created)
        seen[month_key(start)] = start
    months = sorted(seen.values(), reverse=True)
    return [{"month": month_key(start), "label": month_label(start), "period_start": start, "period_end": month_end_exclusive(start)} for start in months]


def month_report(db: Session, tenant_id, month: str) -> dict:
    period_start = parse_month(month)
    period_end = month_end_exclusive(period_start)
    in_month = (Order.created_at >= period_start) & (Order.created_at < period_end)
    currency = db.scalar(select(Business.currency).where(Business.id == tenant_id)) or "PKR"
    order_count = db.scalar(select(func.count()).select_from(Order).where(in_month)) or 0
    unpaid_count = db.scalar(
        select(func.count()).select_from(Order).where(in_month, Order.payment_status == "unpaid")
    ) or 0
    delivered_count = db.scalar(
        select(func.count()).select_from(Order).where(in_month, Order.order_status == "delivered")
    ) or 0
    paid_revenue = db.scalar(
        select(func.coalesce(func.sum(Order.total_minor), 0)).where(in_month, Order.payment_status == "paid")
    ) or 0
    customer_count = db.scalar(select(func.count(distinct(Order.customer_id))).where(in_month)) or 0

    paid_total = func.coalesce(
        func.sum(case((Order.payment_status == "paid", Order.total_minor), else_=0)),
        0,
    )
    customer_rows = db.execute(
        select(
            Customer.id,
            Customer.display_name,
            func.count(Order.id),
            paid_total,
        )
        .join(Order, Order.customer_id == Customer.id)
        .where(in_month)
        .group_by(Customer.id, Customer.display_name)
        .order_by(func.count(Order.id).desc(), Customer.display_name.asc())
    ).all()

    order_rows = []
    for order in db.scalars(select(Order).where(in_month).order_by(Order.created_at.desc())):
        customer = db.get(Customer, order.customer_id)
        order_rows.append(
            {
                "id": order.id,
                "customer_id": order.customer_id,
                "customer_name": customer.display_name if customer else "Customer",
                "total_minor": order.total_minor,
                "payment_status": order.payment_status,
                "order_status": order.order_status,
                "channel": order.channel,
                "created_at": order.created_at,
            }
        )

    return {
        "month": month_key(period_start),
        "period_label": month_label(period_start),
        "period_start": period_start,
        "period_end": period_end,
        "currency": currency,
        "summary": {
            "order_count": int(order_count),
            "unpaid_count": int(unpaid_count),
            "delivered_count": int(delivered_count),
            "paid_revenue_minor": int(paid_revenue),
            "customer_count": int(customer_count),
        },
        "customers": [
            {
                "id": row[0],
                "display_name": row[1],
                "order_count": int(row[2]),
                "paid_revenue_minor": int(row[3] or 0),
            }
            for row in customer_rows
        ],
        "orders": order_rows,
    }
