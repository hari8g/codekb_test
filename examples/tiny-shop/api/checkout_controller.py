from services.order_service import OrderService

orders = OrderService()


def checkout(request):
    # Entry point: a shopper presses "Pay" on the cart page.
    cart = request["cart"]
    customer = request["customer"]
    if not cart["items"]:
        return {"status": 400, "error": "Your cart is empty"}
    order = orders.place_order(cart, customer)
    return {"status": 200, "order_id": order["id"]}
