from services.inventory_service import InventoryService
from services.notify import send_receipt
from services.payment_service import PaymentService


class OrderService:
    def __init__(self):
        self.inventory = InventoryService()
        self.payments = PaymentService()

    def place_order(self, cart, customer):
        # Order workflow: check the cart, hold the stock, take the money, send the receipt.
        self.validate_cart(cart)
        total = sum(item["price"] * item["quantity"] for item in cart["items"])
        reserved = self.inventory.reserve_stock(cart["items"])
        if not reserved:
            raise ValueError("An item in your cart is out of stock")
        payment = self.payments.charge_card(customer, total)
        if payment["status"] != "paid":
            self.inventory.release(cart["items"])
            raise ValueError("Payment was declined")
        order = {
            "id": f"order-{customer['id']}-{len(cart['items'])}",
            "customer": customer,
            "items": cart["items"],
            "total": total,
            "payment": payment,
        }
        send_receipt(order)
        return order

    def validate_cart(self, cart):
        # A cart must have items, positive quantities and no more than 20 lines.
        if not cart.get("items"):
            raise ValueError("Cart is empty")
        if len(cart["items"]) > 20:
            raise ValueError("Too many items in one order")
        for item in cart["items"]:
            if item["quantity"] <= 0:
                raise ValueError("Quantity must be at least 1")
            if item["price"] < 0:
                raise ValueError("Price cannot be negative")
        return True
