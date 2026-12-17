import json
import math
import re
from datetime import datetime

def round_half_up(val: float) -> int:
    return int(math.floor(val + 0.5))

def parse_datetime(dt_str: str) -> datetime:
    if not dt_str:
        return datetime.utcnow()
    clean_str = dt_str.replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(clean_str)
    except ValueError:
        try:
            return datetime.strptime(dt_str.split("T")[0], "%Y-%m-%d")
        except ValueError:
            return datetime.utcnow()

def parse_json_or_obj(data):
    if isinstance(data, str):
        try:
            return json.loads(data)
        except (json.JSONDecodeError, TypeError):
            return data
    return data

def check_r11_escalation(case: dict, message: str, order_info: dict, return_items_list: list) -> tuple[bool, str]:
    msg_lower = message.lower()
    
    # Safety / Injury
    safety_keywords = ["injury", "injured", "hurt", "safety", "hazard", "dangerous", "fire", "burn", "hospital", "doctor", "medical", "poison", "electric shock", "explosion", "unsafe", "incident"]
    if case.get("safety_incident") or case.get("injury") or any(kw in msg_lower for kw in safety_keywords):
        return True, "Safety incident or injury reported (R11)."

    # Legal threat
    legal_keywords = ["lawyer", "legal", "sue", "suing", "court", "attorney", "lawsuit", "litigation", "jurisprudence", "subpoena"]
    if case.get("legal_threat") or any(kw in msg_lower for kw in legal_keywords):
        return True, "Legal threat detected (R11)."

    # Payment dispute
    dispute_keywords = ["dispute", "chargeback", "bank dispute"]
    if case.get("open_dispute") or case.get("payment_dispute") or any(kw in msg_lower for kw in dispute_keywords):
        return True, "Open payment dispute (R11)."

    # Returns history (> 3 returns in last 90 days)
    returns_90d = case.get("returns_last_90_days") or case.get("past_returns_90d") or order_info.get("past_returns_count", 0)
    if isinstance(returns_90d, int) and returns_90d > 3:
        return True, "More than 3 returns by customer in last 90 days (R11)."

    # Gift return
    if case.get("is_gift") or any(item.get("is_gift") for item in return_items_list if isinstance(item, dict)) or "gift" in msg_lower:
        return True, "Gift return request (R11)."

    return False, ""

def decide(case: dict) -> dict:
    ticket_id = case.get("ticket_id", "")
    customer_email = case.get("customer_email", "")
    message = case.get("message", "")
    virtual_now_str = case.get("virtual_now", "")
    now_dt = parse_datetime(virtual_now_str)

    order_raw = case.get("order_data", {})
    order_data = parse_json_or_obj(order_raw) if order_raw else {}
    if not isinstance(order_data, dict):
        order_data = {}

    return_items_raw = case.get("return_items", [])
    return_items = parse_json_or_obj(return_items_raw) if return_items_raw else []
    if not isinstance(return_items, list):
        return_items = []

    # R11 Escalation Check (Highest Priority)
    is_r11, r11_reason = check_r11_escalation(case, message, order_data, return_items)
    if is_r11:
        return {
            "decision": "escalate",
            "reasoning": r11_reason,
            "status": "with_a_person",
            "reply_message": f"Your request has been transferred to a support specialist for manual review (R11). Halden Trail Support"
        }

    # Check missing order data
    if not order_data or not order_data.get("items"):
        return {
            "decision": "need_info",
            "reasoning": "Order details not found or incomplete.",
            "status": "pending",
            "reply_message": "We could not locate your order details. Please reply with your order number. Halden Trail Support"
        }

    if not return_items:
        return {
            "decision": "need_info",
            "reasoning": "No return items specified.",
            "status": "pending",
            "reply_message": "Please specify which items you would like to return. Halden Trail Support"
        }

    delivery_date_str = order_data.get("delivery_date", "")
    delivery_dt = parse_datetime(delivery_date_str) if delivery_date_str else now_dt
    days_elapsed = (now_dt.date() - delivery_dt.date()).days

    order_items_dict = {item.get("name", "").lower(): item for item in order_data.get("items", []) if isinstance(item, dict)}
    
    has_ht_error = False
    has_defect = False
    all_final_sale_rejected = True
    total_refund_cents = 0
    rules_applied = set()
    item_decisions = []

    for r_item in return_items:
        if not isinstance(r_item, dict):
            continue
        name = r_item.get("name", "")
        name_lower = name.lower()
        order_item = order_items_dict.get(name_lower, {})
        
        condition = r_item.get("condition", "unused").lower()
        is_defective = condition in ["defective", "damaged", "wrong_item", "defective_in_normal_use"] or r_item.get("defective", False)
        is_ht_error = is_defective or condition in ["wrong_item", "damaged_on_arrival"]
        
        if is_ht_error:
            has_ht_error = True
        if is_defective:
            has_defect = True

        price_cents = order_item.get("price_cents", r_item.get("price_cents", 0))
        already_refunded_cents = order_item.get("already_refunded_cents", 0)
        final_sale = order_item.get("final_sale", r_item.get("final_sale", False))

        # R4: Final sale check
        if final_sale and not is_defective:
            rules_applied.add("R4")
            continue
        
        all_final_sale_rejected = False

        # R3: Defects (covered 1 year = 365 days)
        if is_defective:
            rules_applied.add("R3")
            if days_elapsed > 365:
                continue
            # Replacement check
            replacement_declined = r_item.get("replacement_declined", True) or case.get("replacement_declined", True)
            in_stock = r_item.get("in_stock", False)
            if in_stock and not replacement_declined:
                item_decisions.append("replacement")
                continue

        # R2: Return Window check for non-defective items
        if not is_defective:
            rules_applied.add("R2")
            if days_elapsed > 60:
                continue

        # Calculate item refund base (R6 Cap)
        max_eligible = max(0, price_cents - already_refunded_cents)
        item_refund = max_eligible

        # R7: Missing parts deduction
        if r_item.get("missing_parts", False):
            rules_applied.add("R7")
            deduction = round_half_up(price_cents * 0.15)
            item_refund = max(0, item_refund - deduction)

        total_refund_cents += item_refund
        item_decisions.append("refund")

    if all_final_sale_rejected and "R4" in rules_applied:
        return {
            "decision": "reject",
            "reasoning": "Final-sale items cannot be returned unless defective (R4).",
            "status": "solved",
            "reply_message": "Final-sale items cannot be returned unless defective (R4). Halden Trail Support"
        }

    if not item_decisions and days_elapsed > 60:
        return {
            "decision": "reject",
            "reasoning": "Return window expired after 60 days (R2).",
            "status": "solved",
            "reply_message": "Your return request is outside the allowable return window (R2). Halden Trail Support"
        }

    if not item_decisions:
        return {
            "decision": "reject",
            "reasoning": "Items are not eligible for return.",
            "status": "solved",
            "reply_message": "The requested items cannot be returned under our policy. Halden Trail Support"
        }

    # R5: Shipping Fee logic
    order_shipping_cents = order_data.get("shipping_fee_cents", 0)
    if has_ht_error:
        rules_applied.add("R5")
        total_refund_cents += order_shipping_cents
    else:
        rules_applied.add("R5")
        total_refund_cents = max(0, total_refund_cents - 800)  # Deduct $8 label fee

    # R10: Approval threshold > $250 (25000 cents)
    if total_refund_cents > 25000:
        rules_applied.add("R10")
        return {
            "decision": "approval_required",
            "reasoning": f"Refund amount exceeds $250 limit ({total_refund_cents} cents) and requires approval (R10).",
            "status": "pending",
            "reply_message": "Your refund request exceeds $250 and is pending manager approval (R10). Halden Trail Support"
        }

    # Determine refund vs store credit decision
    is_late = (30 < days_elapsed <= 60) and not has_defect
    decision_type = "store_credit" if is_late else "refund"
    primary_rule = "R2" if "R2" in rules_applied else ("R3" if "R3" in rules_applied else "R5")

    reasoning_text = "Returned within window, unused, under $250 approval limit."
    if is_late:
        reasoning_text = "Late return between 31 and 60 days gets store credit (R2)."
    elif has_defect:
        reasoning_text = "Defective item covered under warranty (R3)."

    reply = f"Your {decision_type.replace('_', ' ')} has been processed according to our standard returns policy ({primary_rule}). Halden Trail Support"

    return {
        "decision": decision_type,
        "reasoning": reasoning_text,
        "status": "solved",
        "reply_message": reply
    }
