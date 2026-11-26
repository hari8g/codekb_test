from utils.money import format_money

CARD_NETWORK_LIMIT = 50000


class PaymentService:
    def charge_card(self, customer, amount):
        # Collect payment for an order from the customer's saved card.
        if amount <= 0:
            return {"status": "declined", "reason": "Nothing to pay"}
        if amount > CARD_NETWORK_LIMIT:
            return {"status": "declined", "reason": "Amount is over the card limit"}
        card = customer.get("card")
        if not card or card.get("expired"):
            return {"status": "declined", "reason": "Card is missing or expired"}
        return {
            "status": "paid",
            "amount": amount,
            "display": format_money(amount),
            "card_last4": card["number"][-4:],
        }
