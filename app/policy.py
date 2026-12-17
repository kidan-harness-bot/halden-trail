import math

def decide(case: dict) -> dict:
    if case.get('injury_safety_incident') or case.get('legal_threat') or case.get('open_payment_dispute') or case.get('customer_returns_last_90_days', 0) > 3:
        return {'action': 'hand_to_person', 'amount_cents': 0, 'rules': ['R11']}
    
    if case.get('is_gift_return'):
        return {'action': 'hand_to_person', 'amount_cents': 0, 'rules': ['R11']}

    days = case.get('days_since_delivery', 0)
    is_defective = case.get('is_defective', False)
    is_final_sale = case.get('is_final_sale', False)
    
    if is_final_sale and not is_defective:
        return {'action': 'reject', 'amount_cents': 0, 'rules': ['R4']}

    if is_defective:
        if not case.get('defect_within_one_year', False):
            return {'action': 'reject', 'amount_cents': 0, 'rules': ['R3']}
        if not case.get('replacement_out_of_stock_or_declined', False):
            return {'action': 'exchange', 'amount_cents': 0, 'rules': ['R3']}
    elif days > 60:
        return {'action': 'reject', 'amount_cents': 0, 'rules': ['R2']}

    amount = case.get('paid_cents', 0) - case.get('already_refunded_cents', 0)
    rules = []
    
    if case.get('missing_parts', False):
        amount = int(math.ceil(amount * 0.85))
        rules.append('R7')

    if not case.get('halden_trail_error', False):
        amount -= 800
    
    if amount < 0:
        amount = 0

    if days > 30 and not is_defective:
        action = 'store_credit'
        rules.append('R2')
    else:
        action = 'refund'

    if not case.get('halden_trail_error', False):
        rules.append('R5')
    
    rules.append('R6')
    
    if amount > 25000:
        rules.insert(0, 'R10')
        return {'action': 'request_approval', 'amount_cents': amount, 'rules': rules}

    return {'action': action, 'amount_cents': amount, 'rules': rules}