"""Inputs shared by the T-2.9f diagnostic scenarios."""

from copy import deepcopy

BASE = "calc/T-2.9c/params/params.t29c.yaml"
COVER_L = 3.8158659398618378


def make_params(base, cap_L):
    params = deepcopy(base)
    cfg = params["cycle_model"]
    cfg["oil"]["cap_dead_L"] = cap_L
    cfg["tank"].update(oil_L=58.26, gross_L=83.26)
    cfg["decompression"]["path"][0]["d_mm"] = 9.50
    cfg["decompression"]["path"][1]["Q_max_L_min"] = 1100
    return params
