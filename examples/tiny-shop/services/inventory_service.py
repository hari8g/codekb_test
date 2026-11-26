STOCK = {"tea": 12, "mug": 3, "kettle": 0}


class InventoryService:
    def reserve_stock(self, items):
        # Hold stock for every item, or hold nothing if any item is short.
        for item in items:
            if STOCK.get(item["sku"], 0) < item["quantity"]:
                return False
        for item in items:
            STOCK[item["sku"]] -= item["quantity"]
        return True

    def release(self, items):
        for item in items:
            STOCK[item["sku"]] = STOCK.get(item["sku"], 0) + item["quantity"]
