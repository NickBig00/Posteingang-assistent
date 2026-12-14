"""Cost estimate of one generated or edited image (audit, cost brake, pilot metrics)."""

import os

COST_VARIABLE = "IMAGE_COST_PER_IMAGE_EUR"
DEFAULT_COST_PER_IMAGE_EUR = 0.05


def cost_per_image_eur() -> float:
    """Estimated cost of one image in EUR (env `IMAGE_COST_PER_IMAGE_EUR`, default 0.05)."""
    raw = (os.environ.get(COST_VARIABLE) or "").strip()
    try:
        return float(raw.replace(",", ".")) if raw else DEFAULT_COST_PER_IMAGE_EUR
    except ValueError:
        return DEFAULT_COST_PER_IMAGE_EUR
