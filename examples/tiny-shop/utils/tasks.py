import time

UNPAID_CARTS = []
EXPIRY_SECONDS = 30 * 60


def expire_carts(now=None):
    # Nightly job run by cron: cancel carts left unpaid for 30 minutes.
    now = now or time.time()
    expired = [cart for cart in UNPAID_CARTS if now - cart["created"] > EXPIRY_SECONDS]
    for cart in expired:
        UNPAID_CARTS.remove(cart)
    return len(expired)
