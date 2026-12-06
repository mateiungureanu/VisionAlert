def effective_min_discount(subscription_value, user_value):
    """Threshold for one brand: its own value if set, else the user's default, else none."""
    value = subscription_value if subscription_value is not None else user_value
    return value or None


def passes_min_discount(discount_percentage, threshold):
    """Offers without a discount are always kept; the rest need at least the threshold."""
    if not threshold or discount_percentage is None:
        return True
    return discount_percentage >= threshold
