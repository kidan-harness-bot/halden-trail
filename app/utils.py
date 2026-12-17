import json
import re
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Dict, List, Optional, Tuple

HIGH_RISK_KEYWORDS = [
    "injur",
    "hurt",
    "hospital",
    "safety",
    "hazard",
    "lawyer",
    "attorney",
    "sue",
    "lawsuit",
    "legal action",
    "legal threat",
    "dispute",
    "chargeback",
    "fraud",
    "police",
    "better business bureau",
    "bbb",
]

def round_half_up(amount: Decimal) -> int:
    """Round a Decimal half up to the nearest integer cent."""
    return int(amount.quantize(Decimal("1"), rounding=ROUND_HALF_UP))

def parse_json_field(field_val: Any) -> Any:
    """Parse JSON string safely or return existing object."""
    if isinstance(field_val, str):
        clean_str = field_val.strip()
        if not clean_str:
            return None
        try:
            return json.loads(clean_str)
        except Exception:
            return None
    return field_val

def parse_datetime(dt_str: str) -> datetime:
    """Parse date or ISO datetime string into UTC datetime."""
    dt_str = dt_str.strip()
    if dt_str.endswith("Z"):
        dt_str = dt_str[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(dt_str)
    except ValueError:
        dt = datetime.strptime(dt_str[:10], "%Y-%m-%d")
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt

def calculate_days_between(delivery_str: str, virtual_now_str: str) -> int:
    """Calculate days between delivery and virtual_now (delivery day is day 0)."""
    d_deliv = parse_datetime(delivery_str).date()
    d_now = parse_datetime(virtual_now_str).date()
    return (d_now - d_deliv).days

def check_high_risk(message: str) -> bool:
    """Check if customer message contains injury, legal threat, or dispute keywords."""
    msg_lower = message.lower()
    for pattern in HIGH_RISK_KEYWORDS:
        if re.search(r"\b" + re.escape(pattern), msg_lower):
            return True
    return False

def decide(
    ticket_id: str,
    customer_email: str,
    message: str,
    order_data: str,
    return_items: str,
    virtual_now: str,
) -> Dict[str, str]:
    """Evaluate return/refund request and determine decision, reasoning, status, and reply."""
    # R11 & Defaults: High risk keywords (injury, safety, legal, dispute)
    if check_high_risk(message):
        return {
            "decision": "escalate",
            "reasoning": "Safety incident, legal threat, or dispute mentioned. Escalate to person under R11.",
            "status": "with a person",
            "reply_message": "Your request has been escalated to our specialist team for review (R11). Halden Trail Support",
        }

    # Default: Gift returns handed to a person
    if re.search(r"\bgift\b", message.lower()):
        return {
            "decision": "escalate",
            "reasoning": "Gift return requests are handled by support staff.",
            "status": "with a person",
            "reply_message": "Your gift return request has been transferred to a team member (R11). Halden Trail Support",
        }

    order = parse_json_field(order_data)
    items_to_return = parse_json_field(return_items)

    # Default: Missing order data -> ask for order number
    if not order or not isinstance(order, dict):
        return {
            "decision": "request_info",
            "reasoning": "Order information missing or not found.",
            "status": "pending",
            "reply_message": "Please provide your order number so we can look up your purchase. Halden Trail Support",
        }

    # Check customer return history (R11: more than 3 returns in last 90 days)
    returns_count_90d = order.get("returns_last_90_days", 0)
    if returns_count_90d > 3:
        return {
            "decision": "escalate",
            "reasoning": "Customer has more than 3 returns in the last 90 days (R11).",
            "status": "with a person",
            "reply_message": "Your request is being reviewed by our support team (R11). Halden Trail Support",
        }

    # Missing or empty return items
    if not items_to_return or not isinstance(items_to_return, list):
        return {
            "decision": "request_info",
            "reasoning": "No return items specified in request.",
            "status": "pending",
            "reply_message": "Please specify which items from your order you wish to return. Halden Trail Support",
        }

    delivery_date_str = order.get("delivery_date")
    if not delivery_date_str:
        return {
            "decision": "request_info",
            "reasoning": "Delivery date unavailable for order.",
            "status": "pending",
            "reply_message": "Please provide your delivery confirmation details. Halden Trail Support",
        }

    days = calculate_days_between(delivery_date_str, virtual_now)
    if days < 0:
        days = 0

    order_items_map = {}
    for itm in order.get("items", []):
        order_items_map[itm.get("name")] = itm

    # Categorize items
    has_error_or_defect = False
    all_unused = True
    any_defective = False
    item_subtotals_cents = []
    replacements_offered = False

    for ret in items_to_return:
        item_name = ret.get("name")
        matched_order_item = order_items_map.get(item_name, {})
        condition = (ret.get("condition") or "").lower()
        is_final_sale = matched_order_item.get("final_sale", False)
        is_defective = condition in ["defective", "damaged"] or ret.get("defective", False)
        reason = (ret.get("reason") or "").lower()
        is_company_error = is_defective or "wrong" in reason or "damaged" in reason

        if is_company_error:
            has_error_or_defect = True
        if is_defective:
            any_defective = True
        if condition != "unused":
            all_unused = False

        # R4: Final sale items cannot be returned unless defective
        if is_final_sale and not is_defective:
            return {
                "decision": "reject",
                "reasoning": f"Item {item_name} was final sale and is not defective (R4).",
                "status": "solved",
                "reply_message": "Final-sale items cannot be returned unless defective (R4). Halden Trail Support",
            }

        # R3 & R2: Days check
        if is_defective:
            if days > 365:
                return {
                    "decision": "reject",
                    "reasoning": f"Defective item return exceeds 1-year coverage limit ({days} days) (R3).",
                    "status": "solved",
                    "reply_message": "Defective item claims are limited to 1 year from delivery (R3). Halden Trail Support",
                }
        else:
            if days > 60:
                return {
                    "decision": "reject",
                    "reasoning": f"Return request is past the 60-day limit ({days} days) and item is not defective (R2).",
                    "status": "solved",
                    "reply_message": "Items cannot be returned after 60 days unless defective (R2). Halden Trail Support",
                }
            if days > 30 and condition != "unused":
                return {
                    "decision": "reject",
                    "reasoning": "Used items cannot be returned after 30 days (R2).",
                    "status": "solved",
                    "reply_message": "Only unused items qualify for store credit or exchange between days 31 and 60 (R2). Halden Trail Support",
                }
            if condition != "unused":
                return {
                    "decision": "reject",
                    "reasoning": "Used items are not eligible for standard return unless defective (R2/R3).",
                    "status": "solved",
                    "reply_message": "Items must be unused to qualify for return (R2). Halden Trail Support",
                }

        # Calculate item value
        price_cents = matched_order_item.get("price_cents", 0)
        already_refunded_cents = matched_order_item.get("already_refunded_cents", 0)
        remaining_cents = max(0, price_cents - already_refunded_cents)

        item_amount = Decimal(remaining_cents)
        # R7: Incomplete returns (missing parts -> 15% deduction on that item)
        if ret.get("missing_parts", False):
            item_amount = item_amount * Decimal("0.85")

        item_subtotals_cents.append(item_amount)

        # R3: Offer replacement first for defects if available and not declined
        if is_defective and not ret.get("replacement_declined", False):
            if matched_order_item.get("in_stock", True):
                replacements_offered = True

    # If replacement can be offered for all defective items
    if replacements_offered and any_defective and not has_error_or_defect == False:
        return {
            "decision": "replacement",
            "reasoning": "Item defective within 1 year; offering replacement first (R3).",
            "status": "pending",
            "reply_message": "We are happy to offer a replacement for your defective item (R3). Halden Trail Support",
        }

    # Calculate total refund or credit
    raw_total = sum(item_subtotals_cents, Decimal("0"))

    # R5: Shipping fees
    original_shipping_cents = order.get("original_shipping_fee_cents", 0)
    if has_error_or_defect:
        raw_total += Decimal(original_shipping_cents)
    else:
        raw_total -= Decimal(800)  # $8 return label fee deducted once

    total_cents = max(0, round_half_up(raw_total))

    # R6: Cap: Refund or credit never exceeds what was paid for returned items less anything already refunded
    max_allowed = sum(
        max(0, order_items_map.get(ret.get("name"), {}).get("price_cents", 0) -
               order_items_map.get(ret.get("name"), {}).get("already_refunded_cents", 0))
        for ret in items_to_return
    )
    if has_error_or_defect:
        max_allowed += original_shipping_cents

    total_cents = min(total_cents, max_allowed)

    # Determine action: store_credit (days 31-60 unused) or refund (days <= 30 or defective)
    decision_type = "store_credit" if (days > 30 and not any_defective) else "refund"
    clause = "R2" if not any_defective else "R3"

    # R10: Any single refund or credit above $250 (25000 cents) waits for approval
    if total_cents > 25000:
        return {
            "decision": f"{decision_type}_approval_required",
            "reasoning": f"{decision_type.capitalize()} amount of ${total_cents/100:.2f} exceeds $250.00 limit, submitted to #refund-approvals (R10).",
            "status": "pending",
            "reply_message": f"Your {decision_type} request for ${total_cents/100:.2f} is currently pending supervisor approval ({clause}, R10). Halden Trail Support",
        }

    if decision_type == "store_credit":
        return {
            "decision": "store_credit",
            "reasoning": f"Unused items returned on day {days} qualify for store credit (R2).",
            "status": "solved",
            "reply_message": f"A store credit of ${total_cents/100:.2f} has been issued according to our returns policy ({clause}). Halden Trail Support",
        }

    return {
        "decision": "refund",
        "reasoning": f"Returned within window, unused, under $250 approval limit ({clause}).",
        "status": "solved",
        "reply_message": f"Your refund has been processed according to our standard returns policy ({clause}). Halden Trail Support",
    }
