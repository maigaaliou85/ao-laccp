"""AO-LACCP Experiment 2 revision: matched comparator, audit and reproducibility."""
from __future__ import annotations

import hashlib
import inspect
import json
import time
from dataclasses import dataclass, asdict
from typing import Dict, List, Tuple

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
try:
    import streamlit as st
except ImportError:
    st = None
from scipy import stats

try:
    from cryptography.hazmat.primitives.asymmetric import rsa, ec, padding
    from cryptography.hazmat.primitives import hashes
    CRYPTO_BACKEND_AVAILABLE = True
except Exception:
    CRYPTO_BACKEND_AVAILABLE = False

def compatible_boxplot(ax, data, labels, **kwargs):
    """Call Matplotlib boxplot with the label keyword supported by this version."""
    parameters = inspect.signature(ax.boxplot).parameters
    label_key = "tick_labels" if "tick_labels" in parameters else "labels"
    options = dict(kwargs)
    options[label_key] = labels
    return ax.boxplot(data, **options)


# When this module is loaded by the root dashboard, that dashboard has already
# emitted Streamlit commands. Calling st.set_page_config() here would raise a
# StreamlitAPIException and prevent Full Code 3 from rendering. Configure the
# page only when this file is launched directly with `streamlit run main.py`.
# Actions and MDP values copied from the current AO-LACCP full-framework code.
# Outcome effects below are an explicit evaluation bridge, not present in the original artifact.
ACTIONS = ("Monitor", "Mitigate", "Escalate")
ACTION_MAP = {
    "Monitor": "monitor",
    "Mitigate": "rate_limit",
    "Escalate": "isolate",
}
ACTION_COST = {
    "monitor": 0.00,
    "rate_limit": 0.12,
    "isolate": 0.32,
    "crypto_harden": 0.20,
}
ACTION_LATENCY_MS = {
    "monitor": 2.0,
    "rate_limit": 8.0,
    "isolate": 18.0,
    "crypto_harden": 12.0,
}
ACTION_MITIGATION = {
    "monitor": 0.04,
    "rate_limit": 0.22,
    "isolate": 0.52,
    "crypto_harden": 0.30,
}
THREAT_TYPES = (
    "benign",
    "brute_force",
    "phishing",
    "data_exfiltration",
    "mitm",
    "zero_day",
)
THREAT_PROBS = np.array([0.28, 0.18, 0.16, 0.14, 0.13, 0.11])
PERSISTENCE = {
    "benign": 0.10,
    "brute_force": 0.72,
    "phishing": 0.66,
    "data_exfiltration": 0.82,
    "mitm": 0.78,
    "zero_day": 0.88,
}
ACTION_MATCH = {
    "benign": {
        "monitor": 0.75, "rate_limit": 0.60,
        "isolate": 0.45, "crypto_harden": 0.50,
    },
    "brute_force": {
        "monitor": 0.08, "rate_limit": 0.82,
        "isolate": 0.90, "crypto_harden": 0.10,
    },
    "phishing": {
        "monitor": 0.12, "rate_limit": 0.35,
        "isolate": 0.70, "crypto_harden": 0.10,
    },
    "data_exfiltration": {
