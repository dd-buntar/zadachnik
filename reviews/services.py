def maximum_points(items, *, pages_required):
    """Return the maximum independently of answers and voluntary photos."""
    return sum(
        item["max_points"] for item in items
        if pages_required or not item["proof_without_final_answer"]
    )
