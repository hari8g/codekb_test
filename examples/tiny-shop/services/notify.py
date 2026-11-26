from utils.money import format_money

OUTBOX = []


def send_receipt(order):
    # Email the customer a receipt once the order is paid.
    lines = [f"{item['quantity']} x {item['sku']}" for item in order["items"]]
    message = {
        "to": order["customer"]["email"],
        "subject": f"Your receipt for {order['id']}",
        "body": "\n".join(lines) + f"\nTotal paid: {format_money(order['total'])}",
    }
    OUTBOX.append(message)
    return message
