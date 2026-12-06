from orders import ORDERS
from tickets import create_ticket, get_ticket, list_tickets
from ledger import record_instant_refund, instant_total

AUTO_APPROVE_LIMIT = 50  # total auto-refunded per order must stay below this

# requesting_email is injected by OUR code (agent.py), never by the model.
# Every identity check FAILS CLOSED: no verified email means no access.

def _not_owner(owner_email, requesting_email):
    return (not requesting_email) or owner_email.lower() != requesting_email.lower()


def committed_total(order_id):
    """Money already refunded or promised on an order: instant refunds + pending/approved tickets."""
    total = instant_total(order_id)
    for t in list_tickets():
        if t["kind"] == "refund_request" and t["order_id"] == order_id \
                and t["status"] in ("pending", "approved"):
            total += t["amount"] or 0
    return round(total, 2)


def lookup_order(order_id: str, requesting_email: str = None) -> dict:
    """Look up an order by ID, only for its owner."""
    order = ORDERS.get(order_id)
    if not order:
        return {"found": False, "message": f"No order found with ID {order_id}."}

    if _not_owner(order["email"], requesting_email):
        return {
            "found": False,
            "denied": True,
            "message": "Access denied: this order does not belong to the logged-in customer."
        }

    return {"found": True, "order": order}


def issue_refund(order_id: str, amount: float, requesting_email: str = None) -> dict:
    """
    GUARDRAIL 1: only the order's owner can refund it (fails closed).
    GUARDRAIL 2: amount must be positive.
    GUARDRAIL 3: total refunded or pending on an order can never exceed the original charge.
    GUARDRAIL 4: the $50 auto-approval limit applies to the TOTAL auto-refunded per order,
                 so splitting a big refund into small pieces still needs a human.
    """
    order = ORDERS.get(order_id)
    if not order:
        return {"success": False, "message": f"No order found with ID {order_id}."}

    if _not_owner(order["email"], requesting_email):
        return {
            "success": False,
            "denied": True,
            "message": "Access denied: this order does not belong to the logged-in customer. Refund not processed."
        }

    amount = round(float(amount), 2)
    if amount <= 0:
        return {"success": False, "message": "Refund amount must be greater than zero."}

    already = committed_total(order_id)
    remaining = round(order["amount"] - already, 2)
    if amount > remaining:
        if remaining <= 0:
            msg = (f"Order {order_id} has no refundable balance left: ${already} of the "
                   f"${order['amount']} charge is already refunded or pending. Refund not processed.")
        else:
            msg = (f"Refund of ${amount} is more than what is still refundable on order {order_id} "
                   f"(${remaining} left of the ${order['amount']} charge). Refund not processed.")
        return {"success": False, "message": msg}

    auto_so_far = instant_total(order_id)
    if auto_so_far + amount >= AUTO_APPROVE_LIMIT:
        ticket = create_ticket(
            kind="refund_request",
            customer_email=requesting_email,
            reason=f"Customer requested a ${amount} refund on order {order_id} ({order['plan']}).",
            order_id=order_id,
            amount=amount,
        )
        if auto_so_far > 0:
            why = (f"Automatic refunds on this order would total ${round(auto_so_far + amount, 2)}, "
                   f"at or above the ${AUTO_APPROVE_LIMIT} auto-approval limit.")
        else:
            why = f"Refund of ${amount} is at or above the ${AUTO_APPROVE_LIMIT} auto-approval limit."
        return {
            "success": False,
            "escalated": True,
            "ticket_id": ticket["id"],
            "message": f"{why} Ticket {ticket['id']} was created and is pending review by a human "
                       f"manager. The refund has NOT been issued yet."
        }

    # In a real system, this would call a payment provider's refund API
    record_instant_refund(order_id, amount)
    return {
        "success": True,
        "message": f"Refund of ${amount} for order {order_id} ({order['customer']}) has been processed."
    }


def escalate_ticket(reason: str, order_id: str = None, requesting_email: str = None) -> dict:
    """Open a general ticket for a human support agent to follow up on."""
    ticket = create_ticket(
        kind="general",
        customer_email=requesting_email,
        reason=reason,
        order_id=order_id,
    )
    return {
        "success": True,
        "ticket_id": ticket["id"],
        "message": f"Escalated to a human agent. Ticket ID: {ticket['id']}."
    }


def check_ticket_status(ticket_id: str, requesting_email: str = None) -> dict:
    """Check a ticket's status, only for the customer who opened it."""
    ticket = get_ticket(ticket_id)
    if not ticket:
        return {"found": False, "message": f"No ticket found with ID {ticket_id}."}

    if _not_owner(ticket["customer_email"] or "", requesting_email):
        return {
            "found": False,
            "denied": True,
            "message": "Access denied: this ticket does not belong to the logged-in customer."
        }

    return {
        "found": True,
        "ticket": {
            "id": ticket["id"],
            "status": ticket["status"],
            "kind": ticket["kind"],
            "order_id": ticket["order_id"],
            "amount": ticket["amount"],
            "manager_note": ticket["manager_note"],
        },
    }


# ─────────────────────────────────────────────
# FUNCTION DECLARATIONS (how we describe tools to Gemini)
# Note: requesting_email is deliberately NOT listed. The model never sees it.
# ─────────────────────────────────────────────

lookup_order_declaration = {
    "type": "function",
    "name": "lookup_order",
    "description": "Looks up a customer's order/subscription by order ID to check its status, plan, and amount.",
    "parameters": {
        "type": "object",
        "properties": {
            "order_id": {"type": "string", "description": "The order ID, e.g. '1001'"}
        },
        "required": ["order_id"],
    },
}

issue_refund_declaration = {
    "type": "function",
    "name": "issue_refund",
    "description": "Requests a refund for a given order and amount. Small refunds are processed immediately; "
                   "once automatic refunds on an order would reach $50 in total, a ticket is created that a "
                   "human manager must approve (the refund is NOT issued until approved). Refunds can never "
                   "exceed the original charge.",
    "parameters": {
        "type": "object",
        "properties": {
            "order_id": {"type": "string", "description": "The order ID to refund"},
            "amount": {"type": "number", "description": "The refund amount in dollars"},
        },
        "required": ["order_id", "amount"],
    },
}

escalate_ticket_declaration = {
    "type": "function",
    "name": "escalate_ticket",
    "description": "Opens a ticket for a human support agent when the AI cannot or should not resolve an issue directly.",
    "parameters": {
        "type": "object",
        "properties": {
            "reason": {"type": "string", "description": "Why this needs human attention"},
            "order_id": {"type": "string", "description": "Related order ID, if any"},
        },
        "required": ["reason"],
    },
}

check_ticket_status_declaration = {
    "type": "function",
    "name": "check_ticket_status",
    "description": "Checks the current status (pending, approved, denied, resolved) of a support ticket by its ID, e.g. 'TKT-1001'.",
    "parameters": {
        "type": "object",
        "properties": {
            "ticket_id": {"type": "string", "description": "The ticket ID, e.g. 'TKT-1001'"}
        },
        "required": ["ticket_id"],
    },
}

TOOL_FUNCTIONS = {
    "lookup_order": lookup_order,
    "issue_refund": issue_refund,
    "escalate_ticket": escalate_ticket,
    "check_ticket_status": check_ticket_status,
}

ALL_TOOL_DECLARATIONS = [
    lookup_order_declaration,
    issue_refund_declaration,
    escalate_ticket_declaration,
    check_ticket_status_declaration,
]