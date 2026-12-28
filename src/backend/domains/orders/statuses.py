"""
Which sales-order statuses count as a sale: the single definition shared by analytics, the voice
copilot, sales intelligence and the ML features. The states themselves are produced by the order
state machine (VALID_ORDER_TRANSITIONS in orders/service.py); a test checks that each one is
classified here.
"""

# Paid and still standing. The interface calls these "commandes payées".
PAID_ORDER_STATUSES = ("PAID", "PROCESSING", "PARTIALLY_FULFILLED", "FULFILLED")

# Never written by the state machine. sales_orders.status has no CHECK constraint, so imported or old
# rows can still carry them; they always meant a won sale and stay counted.
LEGACY_WON_ORDER_STATUSES = ("CONFIRMED", "SHIPPED", "DELIVERED", "COMPLETED")

WON_ORDER_STATUSES = PAID_ORDER_STATUSES + LEGACY_WON_ORDER_STATUSES

# Not a sale: not paid yet, cancelled, or paid back in full.
NOT_WON_ORDER_STATUSES = ("DRAFT", "PENDING_PAYMENT", "PAYMENT_AUTHORIZED", "CANCELLED", "REFUNDED")

# Handed over to the customer in full.
FULFILLED_ORDER_STATUSES = ("FULFILLED", "DELIVERED", "COMPLETED")

# Refund requests that reduce revenue. REQUESTED, SUBMITTING, PROCESSING, FAILED and REJECTED do not:
# the money has not moved. APPROVED is no longer written but exists in the schema and in old rows.
SETTLED_REFUND_STATUSES = ("APPROVED", "COMPLETED")
