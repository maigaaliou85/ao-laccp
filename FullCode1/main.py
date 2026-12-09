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
        "monitor": 0.05, "rate_limit": 0.50,
        "isolate": 0.92, "crypto_harden": 0.15,
    },
    "mitm": {
        "monitor": 0.08, "rate_limit": 0.25,
        "isolate": 0.78, "crypto_harden": 0.86,
    },
    "zero_day": {
        "monitor": 0.08, "rate_limit": 0.25,
        "isolate": 0.80, "crypto_harden": 0.72,
    },
}

# Illustrative transition matrix from the original artifact.
ARTIFACT_TRANSITIONS = {
    "Low": np.array([0.70, 0.25, 0.05]),
    "Medium": np.array([0.30, 0.50, 0.20]),
    "High": np.array([0.10, 0.40, 0.50]),
}
ARTIFACT_REWARDS = {
    ("Low", "Monitor"): 10.0,
    ("Medium", "Mitigate"): 20.0,
    ("High", "Escalate"): 30.0,
}
BASE_REWARD_FALLBACK = -5.0


@dataclass(frozen=True)
class Scenario:
    run_id: int
    scenario_id: int
    threat_type: str
    threat_severity: float
    initial_risk: float
    workload: float
    network_load: float
    network_noise: float
    threat_signal: float
    crypto_pressure: float
    service_capacity: float


def clip01(x: float) -> float:
    return float(np.clip(x, 0.0, 1.0))


def generate_scenarios(seed: int, run_id: int, n: int) -> List[Scenario]:
    rng = np.random.default_rng(seed)
    out = []
    ranges = {
        "benign": (0.02, 0.22),
        "brute_force": (0.45, 0.95),
        "phishing": (0.35, 0.88),
        "data_exfiltration": (0.55, 0.98),
        "mitm": (0.48, 0.96),
        "zero_day": (0.60, 1.00),
    }

    for i in range(n):
        threat = str(rng.choice(THREAT_TYPES, p=THREAT_PROBS))
        lo, hi = ranges[threat]
        severity = float(rng.uniform(lo, hi))
        initial = clip01(
            0.45 * severity + 0.25 * rng.beta(2.0, 2.2) + 0.15
        )
        out.append(
            Scenario(
                run_id=run_id,
                scenario_id=i,
                threat_type=threat,
                threat_severity=severity,
                initial_risk=initial,
                workload=float(rng.uniform(0.20, 1.0)),
                network_load=float(rng.uniform(0.15, 1.0)),
                network_noise=float(rng.normal(0, 1)),
                threat_signal=clip01(
                    0.72 * severity + rng.normal(0, 0.12)
                ),
                crypto_pressure=clip01(
                    (0.75 if threat in ("mitm", "zero_day") else 0.25)
                    + rng.normal(0, 0.15)
                ),
                service_capacity=float(rng.uniform(0.75, 1.0)),
            )
        )
    return out


def state_of(s: Scenario) -> str:
    """Map scenario features to the artifact's Low/Medium/High risk states."""
    risk_proxy = clip01(
        0.55 * s.initial_risk
        + 0.30 * s.threat_signal
        + 0.15 * s.threat_severity
    )
    if risk_proxy < 0.35:
        return "Low"
    if risk_proxy < 0.65:
        return "Medium"
    return "High"


def baseline_policy(s: Scenario) -> str:
    """Explicit fixed-threshold baseline, not a claim about all production SOCs."""
    if s.initial_risk >= 0.72 or s.threat_signal >= 0.82:
        return "Escalate"
    if s.threat_signal >= 0.58:
        return "Mitigate"
    return "Monitor"


def outcome(
    s: Scenario,
    action_name: str,
    effectiveness_scale: float = 1.0,
    transition_noise_scale: float = 1.0,
    calibration_factors: Dict[str, float] | None = None,
) -> Dict[str, float]:
    """Shared synthetic outcome equations; effects are assumptions, not calibrated efficacy."""
    action = ACTION_MAP.get(action_name, action_name)
    persistence = PERSISTENCE[s.threat_type]
    calibration_factors = calibration_factors or {}
    factor = float(calibration_factors.get(action, 1.0))

    mitigation = np.clip(
        ACTION_MITIGATION[action]
        * ACTION_MATCH[s.threat_type][action]
        * effectiveness_scale
        * factor,
        0,
        0.95,
    )

    disturbance = (
        0.035 * s.network_noise * transition_noise_scale
        + 0.045 * max(0.0, s.network_load - 0.70)
        + 0.035 * s.workload
    )
    residual = s.threat_severity * persistence * (1.0 - mitigation)
    risk = clip01(0.48 * s.initial_risk + 0.44 * residual + disturbance)

    base_latency = (
        35.0
        + 85.0 * s.network_load
        + 42.0 * s.workload
        + 18.0 * (1.0 / max(s.service_capacity, 0.50) - 1.0)
        + 2.5 * s.network_noise
    )
    latency = max(
        1.0,
        base_latency
        + ACTION_LATENCY_MS[action]
        + 18.0 * ACTION_COST[action],
    )
    service_impact = clip01(
        0.10 * s.workload
        + 0.42 * ACTION_COST[action]
        + 0.10 * max(0.0, s.network_load - s.service_capacity)
    )

    return {
        "resulting_risk": risk,
        "simulated_latency_ms": latency,
        "service_impact_proxy": service_impact,
        "action_cost_proxy": ACTION_COST[action],
        "selected_action_code": float(ACTIONS.index(action_name)),
        "residual_threat_proxy": residual,
    }


def reward_for(state: str, action: str, reward_scale: float = 1.0) -> float:
    """Original illustrative reward table, optionally scaled for sensitivity tests."""
    return float(
        ARTIFACT_REWARDS.get((state, action), BASE_REWARD_FALLBACK)
        * reward_scale
    )


def mdp_transition(
    state: str,
    rng: np.random.Generator,
    transition_mix: float = 1.0,
) -> str:
    """State-dependent, action-independent transition model.

    transition_mix=1 uses the configured rows exactly. Lower values blend
    transition rows toward a uniform distribution for sensitivity analysis.
    This is a model assumption, not empirical calibration.
    """
    probabilities = ARTIFACT_TRANSITIONS[state].astype(float)
    uniform = np.ones(3) / 3.0
    mix = float(np.clip(transition_mix, 0.0, 1.0))
    probabilities = mix * probabilities + (1.0 - mix) * uniform
    probabilities = probabilities / probabilities.sum()
    return str(
        rng.choice(["Low", "Medium", "High"], p=probabilities)
    )


def representative_scenario(state: str, seed: int) -> Scenario:
    rng = np.random.default_rng(seed)
    risk = {"Low": 0.20, "Medium": 0.50, "High": 0.82}[state]
    threat = {
        "Low": "benign",
        "Medium": "brute_force",
        "High": "zero_day",
    }[state]
    severity = {
        "benign": 0.12,
        "brute_force": 0.70,
        "zero_day": 0.88,
    }[threat]
    return Scenario(
        0, 0, threat, severity, risk,
        float(rng.uniform(0.3, 0.8)),
        float(rng.uniform(0.2, 0.8)),
        0.0, clip01(risk), 0.30, 0.90,
    )


def train_q_policy(
    seed: int,
    episodes: int,
    steps_per_episode: int,
    alpha: float,
    gamma: float,
    epsilon: float,
    transition_mix: float = 1.0,
    reward_scale: float = 1.0,
) -> pd.DataFrame:
    """Train the artifact-aligned state/action/reward/transition Q-learning policy."""
    rng = np.random.default_rng(seed)
    states = ["Low", "Medium", "High"]
    q = np.zeros((3, 3), dtype=float)

    for _ in range(episodes):
        state = str(rng.choice(states))
        for _ in range(steps_per_episode):
            if rng.random() < epsilon:
                action = str(rng.choice(ACTIONS))
            else:
                values = q[states.index(state)]
                best = np.flatnonzero(np.isclose(values, values.max()))
                action = ACTIONS[int(rng.choice(best))]

            reward = reward_for(state, action, reward_scale)
            next_state = mdp_transition(state, rng, transition_mix)
            old_value = float(q[states.index(state), ACTIONS.index(action)])
            q[states.index(state), ACTIONS.index(action)] = old_value + alpha * (
                reward + gamma * float(q[states.index(next_state)].max()) - old_value
            )
            state = next_state

    return pd.DataFrame(q, index=states, columns=ACTIONS)


def mdp_transition_table(transition_mix: float = 1.0) -> pd.DataFrame:
    rows = []
    for state, probabilities in ARTIFACT_TRANSITIONS.items():
        uniform = np.ones(3) / 3.0
        p = transition_mix * probabilities + (1.0 - transition_mix) * uniform
        p = p / p.sum()
        for next_state, probability in zip(
            ["Low", "Medium", "High"], p
        ):
            rows.append({
                "Current state": state,
                "Next state": next_state,
                "Transition probability": float(probability),
                "Source": (
                    "Original artifact configured row"
                    if transition_mix == 1.0
                    else "Sensitivity perturbation"
                ),
            })
    return pd.DataFrame(rows)


def q_policy(s: Scenario, q: pd.DataFrame) -> str:
    return str(q.loc[state_of(s)].idxmax())


def parse_action_calibration(
    uploaded_file,
) -> Tuple[Dict[str, float], pd.DataFrame, str]:
    """Derive action-effect multipliers from comparable observed mitigation data.

    Required CSV columns:
    action, observed_mitigation_fraction
    Actions: Monitor/Mitigate/Escalate or monitor/rate_limit/isolate.
    Values must be between 0 and 1.
    """
    df = pd.read_csv(uploaded_file)
    required = {"action", "observed_mitigation_fraction"}
    if not required.issubset(df.columns):
        raise ValueError(
            "Calibration CSV must contain columns: "
            "action, observed_mitigation_fraction"
        )

    df = df.copy()
    df["observed_mitigation_fraction"] = pd.to_numeric(
        df["observed_mitigation_fraction"], errors="coerce"
    )
    values = df["observed_mitigation_fraction"]
    if values.isna().any() or not values.between(0, 1).all():
        raise ValueError(
            "observed_mitigation_fraction must be numeric and between 0 and 1"
        )

    mapping = {
        "monitor": "monitor",
        "mitigate": "rate_limit",
        "rate_limit": "rate_limit",
        "escalate": "isolate",
        "isolate": "isolate",
    }
    df["action_normalized"] = (
        df["action"].astype(str).str.strip().str.lower().map(mapping)
    )
    if df["action_normalized"].isna().any():
        raise ValueError(
            "Action values must be Monitor/Mitigate/Escalate "
            "or monitor/rate_limit/isolate"
        )

    means = (
        df.groupby("action_normalized")["observed_mitigation_fraction"]
        .agg(["mean", "std", "count"])
        .reset_index()
    )
    factors = {}
    for _, row in means.iterrows():
        action = row["action_normalized"]
        factors[action] = float(
            row["mean"] / max(ACTION_MITIGATION[action], 1e-9)
        )

    note = (
        "Calibration multipliers were derived from uploaded observed mitigation "
        "fractions. Use only observations measured under comparable conditions "
        "with a documented outcome definition. This does not calibrate transition "
        "probabilities or latency unless those are separately observed and modeled."
    )
    return factors, means, note


def benchmark_real_crypto_switching(
    seed: int,
    n_events: int = 30,
) -> Tuple[pd.DataFrame, pd.DataFrame, str]:
    """Execute RSA/ECDSA operations and record suite-selection transitions.

    This suite selector is a test policy, not the original dashboard's behavior.
    PQC is excluded unless a validated PQC backend is integrated.
    """
    if not CRYPTO_BACKEND_AVAILABLE:
        return (
            pd.DataFrame(),
            pd.DataFrame(),
            "The Python cryptography package is unavailable; no operations were run.",
        )

    rng = np.random.default_rng(seed)
    events = []
    for i in range(n_events):
        pressure = float(rng.random())
        threat = str(
            rng.choice(["benign", "brute_force", "mitm", "zero_day"])
        )
        if threat in ("mitm", "zero_day") or pressure >= 0.70:
            suite = "Hybrid (RSA+ECDSA)"
        elif pressure >= 0.35:
            suite = "ECDSA"
        else:
            suite = "RSA"

        events.append({
            "event_id": i + 1,
            "threat_type": threat,
            "crypto_pressure": pressure,
            "selected_suite": suite,
        })

    rsa_key = rsa.generate_private_key(
        public_exponent=65537, key_size=2048
    )
    ec_key = ec.generate_private_key(ec.SECP256R1())
    payload = b"AO-LACCP crypto-switch benchmark payload"
    rows = []
    previous = None

    for event in events:
        suite = event["selected_suite"]
        switched = previous is not None and suite != previous
        start_time = time.perf_counter()
        success = True

        try:
            if suite in ("RSA", "Hybrid (RSA+ECDSA)"):
                signature_rsa = rsa_key.sign(
                    payload,
                    padding.PSS(
                        mgf=padding.MGF1(hashes.SHA256()),
                        salt_length=padding.PSS.MAX_LENGTH,
                    ),
                    hashes.SHA256(),
                )
                rsa_key.public_key().verify(
                    signature_rsa,
                    payload,
                    padding.PSS(
                        mgf=padding.MGF1(hashes.SHA256()),
                        salt_length=padding.PSS.MAX_LENGTH,
                    ),
                    hashes.SHA256(),
                )

            if suite in ("ECDSA", "Hybrid (RSA+ECDSA)"):
                signature_ec = ec_key.sign(
                    payload, ec.ECDSA(hashes.SHA256())
                )
                ec_key.public_key().verify(
                    signature_ec, payload, ec.ECDSA(hashes.SHA256())
                )
        except Exception:
            success = False

        elapsed_ms = (time.perf_counter() - start_time) * 1000.0
        rows.append({
            **event,
            "suite_changed_from_previous_event": bool(switched),
            "operation_success": bool(success),
            "sign_verify_elapsed_ms": elapsed_ms,
            "operations_performed": (
                2 if suite != "Hybrid (RSA+ECDSA)" else 4
            ),
        })
        previous = suite

    trace = pd.DataFrame(rows)
    switches = int(trace["suite_changed_from_previous_event"].sum())
    success_rate = (
        float(trace["operation_success"].mean())
        if len(trace) else float("nan")
    )
    summary = pd.DataFrame([{
        "Events": len(trace),
        "Suite transitions observed": switches,
        "Transition rate (excluding first event)": (
            switches / max(1, len(trace) - 1)
        ),
        "Successful sign/verify events": int(
            trace["operation_success"].sum()
        ),
        "Operation success rate": success_rate,
        "Mean sign/verify elapsed ms": float(
            trace["sign_verify_elapsed_ms"].mean()
        ),
        "PQC tested": False,
    }])

    note = (
        "This executes real RSA-2048 and ECDSA P-256 signing/verification and "
        "counts suite-selection changes. It is a separate benchmark harness, "
        "not evidence that the original AO-LACCP dashboard performs these "
        "switches. PQC is not tested; do not claim PQC agility from these results."
    )
    return trace, summary, note



import io
import zipfile
import platform
import sys

POLICIES = ('Baseline', 'Matched deterministic', 'AO-LACCP')
STATES = ('Low', 'Medium', 'High')
METRICS = ('resulting_risk', 'simulated_latency_ms', 'service_impact_proxy', 'action_cost_proxy')
CONTRASTS = (('AO-LACCP','Matched deterministic'), ('AO-LACCP','Baseline'), ('Matched deterministic','Baseline'))
DEFAULT_THRESHOLDS = (.72,.82,.58)

def deterministic_policy(s):
    return dict(zip(STATES,ACTIONS))[state_of(s)]

def threshold_policy(s, thresholds=DEFAULT_THRESHOLDS):
    risk, high, medium = thresholds
    if s.initial_risk >= risk or s.threat_signal >= high:
        return 'Escalate'
    return 'Mitigate' if s.threat_signal >= medium else 'Monitor'

def evaluate(seed, n_runs, n_per_run, q, effectiveness_scale=1., transition_noise_scale=1., calibration_factors=None, thresholds=DEFAULT_THRESHOLDS):
    rows=[]
    for run in range(1,n_runs+1):
        for s in generate_scenarios(seed+run*100_003,run,n_per_run):
            for policy, action in zip(POLICIES,(threshold_policy(s,thresholds),deterministic_policy(s),q_policy(s,q))):
                rows.append(dict(asdict(s), state=state_of(s), policy=policy, selected_action=action, **outcome(s,action,effectiveness_scale,transition_noise_scale,calibration_factors)))
    d=pd.DataFrame(rows); key=['run_id','scenario_id']; g=d.groupby(key)
    assert len(d)==n_runs*n_per_run*3 and not d.duplicated(key+['policy']).any()
    assert not d.isna().any().any() and g.size().eq(3).all() and g.policy.nunique().eq(3).all()
    assert set(d.policy)==set(POLICIES)
    for c in list(Scenario.__dataclass_fields__)+['state']:
        assert g[c].nunique().eq(1).all(), c
    assert np.isfinite(d[list(METRICS)].to_numpy()).all()
    if not d.groupby(key+['selected_action'])[list(METRICS)].nunique().eq(1).all().all():
        raise RuntimeError('Shared outcome invariant failed')
    w=d.pivot(index=key,columns='policy',values=list(METRICS)+['selected_action'])
    w.columns=[f'{m}__{p}' for m,p in w.columns]
    return d,w.reset_index()

def holm(p):
    # Keep the prespecified family size, including undefined tests.
    p=np.asarray(p,float); out=np.full(len(p),np.nan); order=np.argsort(np.where(np.isfinite(p),p,np.inf)); running=0.
    for rank,i in enumerate(order):
        if np.isfinite(p[i]):
            running=max(running,min(1.,(len(p)-rank)*p[i])); out[i]=running
    return out

def summarize(d,w):
    run=d.groupby(['run_id','policy'])[list(METRICS)].mean().unstack('policy')
    rows=[]; diffs=[]; agreements=[]
    for a,b in CONTRASTS:
        contrast=f'{a} minus {b}'
        agreement=w[f'selected_action__{a}']==w[f'selected_action__{b}']
        agreements.append(dict(contrast=contrast, scenarios=len(w), identical_actions=int(agreement.sum()), agreement_rate=float(agreement.mean())))
        for m in METRICS:
            x=(run[m][a]-run[m][b]).to_numpy(float); n=len(x); mean=float(x.mean()); sd=float(x.std(ddof=1)); se=sd/np.sqrt(n); margin=stats.t.ppf(.975,n-1)*se
            constant=bool(np.all(x==x[0])); t,p,dz=(np.nan,np.nan,np.nan) if constant else (mean/se,2*stats.t.sf(abs(mean/se),n-1),mean/sd)
            boot=np.random.default_rng(81000+len(rows)).choice(x,(10000,n),replace=True).mean(axis=1); lo,hi=np.quantile(boot,[.025,.975])
            rows.append(dict(contrast=contrast,metric=m,n_runs=n,df=n-1,mean_difference=mean,sd_difference=sd,ci_low=mean-margin,ci_high=mean+margin,bootstrap_low=lo,bootstrap_high=hi,t=t,p=p,cohen_dz=dz,status='Exact zero differences; test undefined' if constant and mean==0 else 'Constant nonzero differences; test undefined' if constant else 'Paired t test',preferred=a if mean<0 else b if mean>0 else 'Tie'))
            diffs.extend(dict(run_id=i,contrast=contrast,metric=m,difference=v) for i,v in zip(run.index,x))
    summary=pd.DataFrame(rows); summary['holm_p']=holm(summary.p)
    return summary,pd.DataFrame(diffs),pd.DataFrame(agreements)

def policy_audit(q,gamma,transition_mix=1.):
    r=np.array([[reward_for(s,a) for a in ACTIONS] for s in STATES]); p=np.array([ARTIFACT_TRANSITIONS[s] for s in STATES]); p=transition_mix*p+(1-transition_mix)/3
    v=np.linalg.solve(np.eye(3)-gamma*p,r.max(axis=1)); exact=r+gamma*(p@v)[:,None]
    return pd.DataFrame(dict(state=STATES,deterministic=ACTIONS,learned=q.idxmax(axis=1).values,exact_optimal=[ACTIONS[i] for i in exact.argmax(axis=1)],max_abs_q_error=np.max(np.abs(q.to_numpy()-exact),axis=1)))

def run_protocol(seed=20261017,n_runs=40,n_per_run=200,episodes=1500,steps=20,alpha=.1,gamma=.8,epsilon=.15,calibration=None):
    q=train_q_policy(seed+7_000_001,episodes,steps,alpha,gamma,epsilon)
    d,w=evaluate(seed+19_000_003,n_runs,n_per_run,q,calibration_factors=calibration)
    summary,runs,agreement=summarize(d,w)
    counts=d.groupby(['policy','selected_action']).size().reindex(pd.MultiIndex.from_product([POLICIES,ACTIONS],names=['policy','selected_action']),fill_value=0).rename('count').reset_index(); counts['share']=counts['count']/(n_runs*n_per_run)
    desc=d.groupby('policy')[list(METRICS)].agg(['mean','std','median','min','max']); desc.columns=['__'.join(c) for c in desc.columns]; desc=desc.reset_index()
    config=dict(seed=seed,training_seed=seed+7_000_001,test_seed=seed+19_000_003,n_runs=n_runs,n_per_run=n_per_run,episodes=episodes,steps=steps,alpha=alpha,gamma=gamma,epsilon=epsilon,thresholds=DEFAULT_THRESHOLDS,state_weights=[.55,.30,.15],state_boundaries=[.35,.65],state_inputs=['initial_risk','threat_signal','threat_severity'],reward_matrix=[[reward_for(s,a) for a in ACTIONS] for s in STATES],transition_matrix=[ARTIFACT_TRANSITIONS[s].tolist() for s in STATES],calibration=calibration or {},python=platform.python_version(),numpy=np.__version__,pandas=pd.__version__,scipy=__import__('scipy').__version__,source_sha256=hashlib.sha256(open(__file__,'rb').read()).hexdigest(),inference='Conditional on one frozen trained policy; Holm family of 12 planned contrasts/outcomes')
    return dict(detail=d,paired=w,statistics=summary,run_differences=runs,agreement=agreement,action_counts=counts,descriptive=desc,q_table=q.reset_index(names='state'),policy_audit=policy_audit(q,gamma),config=config)

def sensitivity(config):
    c=config; seed=c['seed']; q0=train_q_policy(c['training_seed'],c['episodes'],c['steps'],c['alpha'],c['gamma'],c['epsilon']); rows=[]
    variants=[('Reference',1,1,1,DEFAULT_THRESHOLDS),('Transition mix .5',.5,1,1,DEFAULT_THRESHOLDS),('Uniform transitions',0,1,1,DEFAULT_THRESHOLDS),('Effectiveness -25%',1,.75,1,DEFAULT_THRESHOLDS),('Effectiveness +25%',1,1.25,1,DEFAULT_THRESHOLDS),('Noise -25%',1,1,.75,DEFAULT_THRESHOLDS),('Noise +25%',1,1,1.25,DEFAULT_THRESHOLDS),('Thresholds -0.05',1,1,1,(.67,.77,.53)),('Thresholds +0.05',1,1,1,(.77,.87,.63))]
    for label,mix,eff,noise,thresholds in variants:
        q=q0 if mix==1 else train_q_policy(c['training_seed'],c['episodes'],c['steps'],c['alpha'],c['gamma'],c['epsilon'],transition_mix=mix)
        d,w=evaluate(c['test_seed'],c['n_runs'],c['n_per_run'],q,eff,noise,c['calibration'],thresholds)
        for a,b in CONTRASTS:
            row=dict(condition=label,contrast=f'{a} minus {b}',transition_mix=mix,effectiveness=eff,noise=noise,thresholds=str(thresholds))
            for m in METRICS: row[m]=float((w[f'{m}__{a}'].astype(float)-w[f'{m}__{b}'].astype(float)).mean())
            rows.append(row)
    return pd.DataFrame(rows)

def bundle(result):
    buf=io.BytesIO()
    with zipfile.ZipFile(buf,'w',zipfile.ZIP_DEFLATED) as z:
        hashes={}
        for name,value in result.items():
            filename=name+('.csv' if isinstance(value,pd.DataFrame) else '.json'); data=(value.to_csv(index=False) if isinstance(value,pd.DataFrame) else json.dumps(value,indent=2,sort_keys=True)).encode(); z.writestr(filename,data); hashes[filename]=hashlib.sha256(data).hexdigest()
        z.writestr('manifest.json',json.dumps(hashes,indent=2))
    return buf.getvalue()

# Dashboard adaptation: shared disturbances, no policy-specific penalties.
from dataclasses import replace
SCENARIOS = ('Normal Operating Conditions', 'Latency Spike', 'Adversarial Signal', 'Compliance Drift', 'Combined Multi-Threat')


def dashboard_protocol(case, seed=20261017, n_runs=40, n_per_run=200):
    q = train_q_policy(seed+7_000_001, 1500, 20, .1, .8, .15)
    rows = []
    for run in range(1, n_runs+1):
        for s in generate_scenarios(seed+19_000_003+run*100_003, run, n_per_run):
            if case in (SCENARIOS[2], SCENARIOS[4]):
                s = replace(s, initial_risk=clip01(s.initial_risk+.08),
                            threat_signal=clip01(s.threat_signal+.08))
            # Compliance drift is a contextual label only: no validated compliance model.
            delay = 50.0 if case in (SCENARIOS[1], SCENARIOS[4]) else 0.0
            for policy, action in zip(POLICIES, (threshold_policy(s), deterministic_policy(s), q_policy(s,q))):
                y = outcome(s, action)
                y['simulated_latency_ms'] += delay
                rows.append(dict(asdict(s), state=state_of(s), shared_extra_latency_ms=delay,
                                 policy=policy, selected_action=action, **y))
    d = pd.DataFrame(rows)
    key = ['run_id','scenario_id']
    g = d.groupby(key)
    assert len(d)==3*n_runs*n_per_run and not d.duplicated(key+['policy']).any()
    assert g.policy.nunique().eq(3).all() and not d.isna().any().any()
    assert g[list(Scenario.__dataclass_fields__)+['state','shared_extra_latency_ms']].nunique().eq(1).all().all()
    assert np.isfinite(d[list(METRICS)].to_numpy()).all()
    assert d.groupby(key+['selected_action'])[list(METRICS)].nunique().eq(1).all().all()
    w = d.pivot(index=key,columns='policy',values=list(METRICS)+['selected_action'])
    w.columns = [f'{m}__{p}' for m,p in w.columns]
    w = w.reset_index()
    summary, runs, agreement = summarize(d,w)
    desc = d.groupby('policy')[list(METRICS)].agg(['mean','std','median'])
    desc.columns = ['__'.join(c) for c in desc.columns]
    counts = pd.crosstab(d.policy,d.selected_action).reindex(index=POLICIES,columns=ACTIONS,fill_value=0)
    config = dict(case=case, seed=seed, n_runs=n_runs,n_per_run=n_per_run, episodes=1500,steps=20,alpha=.1,gamma=.8,epsilon=.15,thresholds=DEFAULT_THRESHOLDS,shared_latency_spike_ms=50,shared_adversarial_increment=.08,compliance_drift='Context only; not operationally modeled',source_sha256=hashlib.sha256(open(__file__,'rb').read()).hexdigest())
    return dict(detail=d,paired=w,statistics=summary,run_differences=runs,agreement=agreement,descriptive=desc.reset_index(),action_counts=counts.reset_index(),q_table=q.reset_index(names='state'),policy_audit=policy_audit(q,.8),config=config)


def historical_demo(case):
    # Exact original draw order and adjustments; historical illustration ONLY.
    rng=np.random.RandomState(42); n=30
    d=pd.DataFrame({'Baseline_Risk':rng.normal(.55,.08,n),'AO-LACCP_Risk':rng.normal(.32,.05,n),'Baseline_Latency':rng.normal(210,25,n),'AO-LACCP_Latency':rng.normal(120,15,n),'Baseline_Agility':rng.normal(1,.2,n),'AO-LACCP_Agility':rng.normal(1.8,.25,n)})
    for c in ['Baseline_Risk','AO-LACCP_Risk']: d[c]=d[c].clip(0,1)
    if case in (SCENARIOS[1],SCENARIOS[4]):
        d['Baseline_Latency']+=50; d['AO-LACCP_Latency']+=15
    if case in (SCENARIOS[2],SCENARIOS[4]):
        d['Baseline_Risk']=(d['Baseline_Risk']+.08).clip(0,1); d['AO-LACCP_Risk']=(d['AO-LACCP_Risk']+.03).clip(0,1)
    if case in (SCENARIOS[3],SCENARIOS[4]):
        d['Baseline_Agility']-=.05; d['AO-LACCP_Agility']-=.02
    return d


# ============================================================
# Operational advisory layer: never changes experimental data.
# ============================================================
ADVISORY_CONTROLS = {
    'benign': ('Routine monitoring', 'Access reviews', 'Vulnerability management'),
    'brute_force': ('Phishing-resistant MFA', 'Authentication rate limiting', 'IAM and authentication log review'),
    'phishing': ('Email filtering and sandboxing', 'Phishing-resistant MFA', 'Review suspicious sessions'),
    'data_exfiltration': ('Data loss prevention (DLP)', 'Review outbound transfers', 'Restrict unauthorized sensitive-data access'),
    'mitm': ('TLS certificate validation', 'Mutual TLS where appropriate', 'Network detection and response'),
    'zero_day': ('EDR behavioral detection', 'Threat hunting', 'Network segmentation'),
}
EXTRA_CONTROLS = {
    'Ransomware': ('EDR and XDR', 'Immutable backup verification', 'Segmentation and containment review'),
    'DDoS': ('DDoS protection', 'Traffic filtering', 'Capacity and failover review'),
    'Insider threat': ('UEBA', 'Privileged access management', 'DLP and access review'),
    'API attacks': ('API gateway', 'Authorization testing', 'Rate limiting and WAF'),
    'Supply chain attacks': ('SBOM review', 'Dependency scanning', 'Software integrity verification'),
    'Cloud misconfiguration': ('CSPM / CNAPP', 'IAM review', 'Configuration remediation'),
    'Payment fraud': ('Transaction monitoring', 'Behavioral analytics', 'Step-up authentication'),
}


def advisory_record(s, q, context, budget, delay=0.0):
    """Read-only decision support for one synthetic incident."""
    contributions = [.55*s.initial_risk, .30*s.threat_signal, .15*s.threat_severity]
    state = state_of(s)
    actions = [threshold_policy(s), deterministic_policy(s), q_policy(s,q)]
    rows = []
    for policy, action in zip(POLICIES, actions):
        y = outcome(s, action)
        y['simulated_latency_ms'] += delay
        rows.append(dict(policy=policy, action=action, **y))
    return dict(context=context, inputs=asdict(s), score=clip01(sum(contributions)),
                contributions=contributions, state=state, action=actions[-1],
                priority={'Low':'P3','Medium':'P2','High':'P1'}[state],
                budget_ms=budget, shared_delay_ms=delay, policies=rows,
                q_values={a:float(q.loc[state,a]) for a in ACTIONS},
                controls=list(ADVISORY_CONTROLS[s.threat_type])+list(PRIORITY_CONTROLS[state]),
                status='Advisory only; no controls executed')


# Illustrative incident presets only; never used by the batch evaluation.
def incident_preset(case):
    return dict(zip(('adv_risk', 'adv_signal', 'adv_severity'), {
        SCENARIOS[0]: (.20, .15, .25),
        SCENARIOS[1]: (.40, .35, .45),
        SCENARIOS[2]: (.75, .85, .90),
        SCENARIOS[3]: (.50, .40, .60),
        SCENARIOS[4]: (.90, .95, .95),
    }[case]))


PRIORITY_CONTROLS = {
    'Low': ('Routine SIEM monitoring', 'Routine vulnerability and access review'),
    'Medium': ('SOC analyst investigation', 'Enhanced EDR monitoring and targeted mitigation review'),
    'High': ('Urgent incident escalation', 'Authorized containment and isolation assessment', 'Forensic and service-continuity review'),
}


def advisory_dashboard(case, governance, crypto, compliance):
    st.sidebar.markdown('---')
    st.sidebar.header('Cyber risk intelligence')
    environment = st.sidebar.selectbox('Financial environment', ['Digital banking','FinTech','Mobile money','Payment gateway','ATM network'], key='adv_env')
    threat = st.sidebar.selectbox('Modeled threat', list(ADVISORY_CONTROLS), format_func=lambda x:x.replace('_',' ').title(), key='adv_threat')
    extra = st.sidebar.selectbox('Additional advisory threat (not simulated)', ['None']+list(EXTRA_CONTROLS), key='adv_extra')
    auto_risk = st.sidebar.checkbox('Load illustrative risk inputs automatically', value=True, key='adv_auto_risk')
    preset = incident_preset(case)
    if (st.session_state.get('adv_preset_case') != case
            or st.session_state.get('adv_preset_auto') != auto_risk
            or auto_risk):
        for key, value in preset.items():
            st.session_state[key] = value
    st.session_state['adv_preset_case'] = case
    st.session_state['adv_preset_auto'] = auto_risk
    risk = st.sidebar.slider('Initial risk',0.,1.,step=.01,key='adv_risk',disabled=auto_risk)
    signal = st.sidebar.slider('Threat signal',0.,1.,step=.01,key='adv_signal',disabled=auto_risk)
    severity = st.sidebar.slider('Threat severity',0.,1.,step=.01,key='adv_severity',disabled=auto_risk)
    st.sidebar.caption('Illustrative case presets, not calibrated measurements. Turn off automatic inputs to edit. Case changes reload presets; risk and priority are calculated from effective inputs.')
    workload = st.sidebar.slider('System workload',0.,1.,.60,.01,key='adv_work')
    load = st.sidebar.slider('Network load',0.,1.,.55,.01,key='adv_load')
    capacity = st.sidebar.slider('Service capacity',.50,1.,.90,.01,key='adv_cap')
    noise = st.sidebar.slider('Network noise (synthetic)',-3.,3.,0.,.1,key='adv_noise')
    budget = st.sidebar.number_input('Illustrative latency budget (ms)',min_value=1.,value=100.,key='adv_budget')
    criticality = st.sidebar.selectbox('Asset criticality (context)', ['Standard','Important','Critical'],key='adv_asset')
    s = Scenario(0,0,threat,severity,risk,workload,load,noise,signal,.25,capacity)
    if case in (SCENARIOS[2],SCENARIOS[4]):
        s=replace(s,initial_risk=clip01(risk+.08),threat_signal=clip01(signal+.08))
    delay=50. if case in (SCENARIOS[1],SCENARIOS[4]) else 0.
    # Separate training instance, same fixed reference configuration as evaluation.
    q=st.cache_data(show_spinner=False)(train_q_policy)(20261017+7_000_001,1500,20,.1,.8,.15)
    context=dict(environment=environment,case=case,asset_criticality=criticality,governance=governance,crypto=crypto,compliance=compliance,additional_advisory_threat=extra,risk_input_mode='Automatic illustrative preset' if auto_risk else 'Manual override')
    a=advisory_record(s,q,context,budget,delay)
    st.sidebar.markdown('---')
    st.sidebar.metric('Composite risk',f"{a['score']:.3f}")
    st.sidebar.caption('Adversarial and combined cases add 0.08 to risk and signal, clipped to 1.0. Compliance drift and latency do not directly enter the risk equation.')
    getattr(st.sidebar,{'High':'error','Medium':'warning','Low':'success'}[a['state']])(a['state']+' risk | '+a['priority'])
    st.sidebar.write('Learned action:',a['action'])
    st.sidebar.caption('Advisory controls (not deployed)')
    for control in a['controls']: st.sidebar.write('• '+control)
    st.caption('Interactive incident demonstration — independent of the batch evaluation. All recommendations are illustrative and require professional review.')
    tabs=st.tabs(['Executive overview','Threat intelligence','Risk assessment','AI decision engine','Explainability','Zero Trust','SOC operations','Cryptography','Governance','Cyber resilience','Audit report'])
    with tabs[0]:
        cols=st.columns(4)
        for col,label,value in zip(cols,['Composite risk','Risk state','Learned action','SOC priority'],[f"{a['score']:.3f}",a['state'],a['action'],a['priority']]): col.metric(label,value)
        st.progress(a['score'])
        st.subheader('Recommended cybersecurity measures')
        for control in a['controls']: st.write('• '+control)
        st.dataframe(pd.DataFrame(a['policies'])[['policy','action']+list(METRICS)],use_container_width=True)
        if a['policies'][-1]['simulated_latency_ms']>budget: st.warning('Modeled AO-LACCP latency exceeds the illustrative budget. Review service impact before authorizing action.')
        else: st.info('Modeled AO-LACCP latency is within the illustrative budget.')
    with tabs[1]:
        st.write('Modeled threat:',threat.replace('_',' ').title())
        st.write('Financial context:',environment)
        for control in a['controls']: st.write('• '+control)
        if extra!='None':
            st.warning(extra+' is advisory only; it does not enter the simulation.')
            for control in EXTRA_CONTROLS[extra]: st.write('• '+control)
    with tabs[2]:
        st.latex(r'S=\operatorname{clip}(0.55R+0.30T+0.15V,0,1)')
        st.write('Effective inputs after shared scenario adjustments:',asdict(s))
        st.table(pd.DataFrame({'State':['Low','Medium','High'],'Score interval':['[0, 0.35)','[0.35, 0.65)','[0.65, 1]']}))
        st.bar_chart(pd.DataFrame({'Contribution':a['contributions']},index=['Initial risk','Threat signal','Threat severity']))
        st.caption('Asset criticality is context only and does not change the existing risk equation.')
    with tabs[3]:
        st.subheader('Frozen Q-table'); st.dataframe(q)
        st.subheader('Analytical policy audit'); st.dataframe(policy_audit(q,.8))
        st.subheader('Policy decisions'); st.dataframe(pd.DataFrame(a['policies']))
        st.info('Action-independent transitions imply that the immediate reward-maximizing action is analytically optimal. Learning is not assumed superior.')
    with tabs[4]:
        st.write(f"Score {a['score']:.4f} maps to {a['state']} risk. The learned policy selects {a['action']} using the largest Q-value in that state (first maximum on ties).")
        st.bar_chart(pd.DataFrame({'Q-value':a['q_values']}))
        st.write('Learned and matched deterministic decisions agree:',a['policies'][1]['action']==a['action'])
        st.caption('Exact rule and Q-value trace, not a separate AI explanation model. Latency budget is advisory and does not change the learned policy.')
    with tabs[5]:
        st.subheader('Zero Trust advisory — NIST SP 800-207')
        st.table(pd.DataFrame([('Identity','Review authentication and active sessions'),('Least privilege','Review access permissions'),('Device posture','Verify endpoint security'),('Microsegmentation','Review access paths and lateral movement'),('Continuous verification','Reassess identity and device signals'),('Data protection','Review encryption and DLP')],columns=['Domain','Recommendation']))
        if a['state']=='High': st.warning('Prioritize access restriction and containment review with an authorized analyst.')
    with tabs[6]:
        st.metric('Proposed incident priority',a['priority'])
        st.write('Suggested owner:',{'Low':'SOC Tier 1','Medium':'SOC Tier 2','High':'Incident response lead / SOC Tier 2'}[a['state']])
        st.write('Suggested technologies: SIEM, SOAR, EDR/XDR, NDR, threat intelligence and DLP as appropriate.')
        st.write('Workflow: Detect → Analyze → Prioritize → Authorize → Contain → Recover → Document')
        st.warning('Priority is an illustrative mapping, not an actual incident ticket. No SOC integration or automated response is executed.')
    with tabs[7]:
        st.write('Selected cryptographic context:',crypto)
        st.table(pd.DataFrame([('Data at rest','Review approved AES encryption and key management'),('Data in transit','Review TLS 1.3 and certificate validation'),('Service authentication','Consider mutual TLS'),('Key compromise','Review revocation and rotation'),('PQC readiness','Inventory dependencies; assess ML-KEM and ML-DSA migration'),('Latency','Benchmark approved alternatives before deployment')],columns=['Condition','Advisory measure']))
        st.caption('No cryptographic switching or agility measurement is performed by this advisory layer.')
    with tabs[8]:
        st.write('Selected frameworks:',', '.join(governance) or 'None')
        st.write('Selected target compliance assurance:',compliance)
        st.table(pd.DataFrame([('NIST CSF 2.0','ID.RA-05 / ID.RA-06: risk assessment and response'),('NIST CSF 2.0','RS.MA-03 / RS.MA-04: prioritization and escalation'),('ISO 27001','Review information security controls'),('PCI DSS','Review applicable payment-card controls'),('GDPR','Review applicable personal-data obligations'),('SOX','Review applicable financial reporting controls')],columns=['Reference','Review area']))
        st.caption('Conceptual references only; no compliance certification or control effectiveness assessment.')
    with tabs[9]:
        st.write('Recommended resilience actions: verify backups, review recovery procedures, assess service dependencies, validate failover readiness and document recovery decisions.')
        if criticality=='Critical': st.warning('Review business continuity and service owner authorization before disruptive containment.')
        st.write('Modeled service impact proxy:',a['policies'][-1]['service_impact_proxy'])
        st.caption('No actual recovery time or operational resilience is measured.')
    with tabs[10]:
        st.json(a)
        st.download_button('Download incident advisory JSON',json.dumps(a,indent=2,default=str),'incident_advisory.json','application/json',key='adv_json')
        st.download_button('Download incident policy comparison CSV',pd.DataFrame(a['policies']).to_csv(index=False),'incident_comparison.csv','text/csv',key='adv_csv')
        st.caption('Snapshot export, not a persistent or tamper-proof audit log.')


# Advisory context presets: independent of the scientific simulation engine.
GOVERNANCE_OPTIONS = ['ISO 27001', 'GDPR', 'PCI DSS', 'NIST CSF', 'SOX']
CRYPTO_OPTIONS = ['RSA', 'ECC', 'PQC', 'Hybrid', 'Retain approved existing model']
COMPLIANCE_OPTIONS = ['Low', 'Medium', 'High', 'Very High']


def scenario_context(case):
    """Return illustrative scenario-specific recommendations, not compliance findings."""
    profiles = {
        SCENARIOS[0]: (['ISO 27001', 'NIST CSF'], 'ECC', 'High',
            'Maintain routine risk management and approved cryptographic configurations.',
            'Review TLS 1.3, approved elliptic-curve configurations and key lifecycle controls.'),
        SCENARIOS[1]: (['ISO 27001', 'NIST CSF', 'PCI DSS'], 'ECC', 'High',
            'Review service availability and payment security where applicable; benchmark before changing cryptography.',
            'Benchmark approved ECC and existing configurations; preserve security strength and certificate validation.'),
        SCENARIOS[2]: (['ISO 27001', 'NIST CSF', 'GDPR'], 'Hybrid', 'Very High',
            'Prioritize incident response, sensitive-data protection and applicable privacy obligations.',
            'Review TLS, key revocation and rotation; assess approved classical/PQC hybrid migration where appropriate.'),
        SCENARIOS[3]: (['ISO 27001', 'NIST CSF', 'PCI DSS', 'GDPR', 'SOX'], 'Retain approved existing model', 'Very High',
            'Review applicable obligations and evidence gaps; do not infer actual compliance from a scenario label.',
            'Inventory keys and certificates, review approved parameters and migration needs; retain approved algorithms unless evidence justifies change.'),
        SCENARIOS[4]: (['ISO 27001', 'NIST CSF', 'PCI DSS', 'GDPR', 'SOX'], 'Hybrid', 'Very High',
            'Coordinate incident response, service continuity and applicable regulatory review across simultaneous disturbances.',
            'Review key compromise, TLS and approved hybrid migration options; benchmark latency before deployment.'),
    }
    governance, crypto, compliance, rationale, controls = profiles[case]
    return dict(governance=list(governance), crypto=crypto, compliance=compliance,
                rationale=rationale, controls=controls)


def main():
    st.title('AO-LACCP | Cyber Risk Intelligence & Decision Support')
    st.warning('Synthetic model only. No predetermined policy advantage. Action effects and thresholds are assumptions, not empirically calibrated banking parameters.')
    case=st.sidebar.selectbox('Case Study / Threat Scenario',SCENARIOS,key='fc1_case')
    recommended = scenario_context(case)
    automatic = st.sidebar.checkbox('Automatically select recommended context', value=True, key='fc1_auto_context')
    # Update widget state BEFORE creating widgets. Preserve manual edits on ordinary reruns.
    if (st.session_state.get('fc1_context_case') != case
            or st.session_state.get('fc1_context_auto') != automatic
            or automatic):
        st.session_state['fc1_gov'] = list(recommended['governance'])
        st.session_state['fc1_crypto'] = recommended['crypto']
        st.session_state['fc1_compliance'] = recommended['compliance']
    st.session_state['fc1_context_case'] = case
    st.session_state['fc1_context_auto'] = automatic
    governance = st.sidebar.multiselect('Governance frameworks (advisory)', GOVERNANCE_OPTIONS, key='fc1_gov', disabled=automatic)
    crypto = st.sidebar.selectbox('Cryptographic model (advisory)', CRYPTO_OPTIONS, key='fc1_crypto', disabled=automatic)
    compliance = st.sidebar.selectbox('Target compliance assurance level', COMPLIANCE_OPTIONS, key='fc1_compliance', disabled=automatic)
    st.sidebar.caption('Turn off automatic selection to customize the context. Changing the case loads its recommended defaults.')
    st.subheader('Selected context')
    st.table(pd.DataFrame([
        ('Case study / threat scenario', case),
        ('Governance frameworks', ', '.join(governance) or 'None'),
        ('Cryptographic model', crypto),
        ('Target compliance assurance', compliance),
        ('Selection mode', 'Automatic recommendation' if automatic else 'Manual override'),
    ], columns=['Context', 'Selected value']))
    st.info('Scenario rationale: ' + recommended['rationale'])
    st.write('Recommended cryptographic controls:', recommended['controls'])
    st.caption('Recommendations are illustrative and subject to applicability, asset requirements and professional review. Target assurance is not measured compliance. Cryptographic selections do not switch algorithms or alter experimental outcomes. Compliance drift has no validated numerical effect.')
    advisory_dashboard(case, governance, crypto, compliance)
    st.header('Supplementary matched computational evaluation')
    st.markdown('Primary contrast: AO-LACCP versus matched deterministic. Original threshold baseline is secondary. Action-independent transitions imply the reward-maximizing deterministic policy is analytically optimal in this model.')
    if st.button('Run matched evaluation',key='fc1_run'):
        with st.spinner('Evaluating shared scenarios'):
            st.session_state['fc1_result']=dashboard_protocol(case)
    if 'fc1_result' in st.session_state:
        r=st.session_state['fc1_result']; d=r['detail']; c=r['config']
        st.success(f"Pairing checks passed: {len(d):,} policy observations across {c['n_runs']} runs.")
        st.caption('Executed case: '+c['case']+'. Results refer to the last executed case.')
        st.subheader('Descriptive sample'); st.dataframe(d.head(12))
        for name in ['descriptive','q_table','policy_audit','agreement','action_counts','statistics']:
            st.subheader(name.replace('_',' ').title()); st.dataframe(r[name],use_container_width=True)
        st.caption('Paired run-level tests, Holm adjustment over 12 comparisons. Zero differences have undefined test statistics; they are not a formal equivalence test.')
        for m in METRICS:
            per=d.groupby(['run_id','policy'])[m].mean().unstack()
            fig,ax=plt.subplots(figsize=(8,4)); ax.bar(list(POLICIES),per[list(POLICIES)].mean(),yerr=per[list(POLICIES)].std(),capsize=5); ax.set_ylabel(m); ax.set_title('Run means and SD'); fig.tight_layout(); st.pyplot(fig); plt.close(fig)
            fig,ax=plt.subplots(figsize=(8,4)); compatible_boxplot(ax,[per[p] for p in POLICIES],list(POLICIES),showmeans=True); ax.set_ylabel(m); fig.tight_layout(); st.pyplot(fig); plt.close(fig)
        st.subheader('Performance summary: AO-LACCP minus original baseline')
        for _,row in r['statistics'].query("contrast == 'AO-LACCP minus Baseline'").iterrows():
            st.metric(row['metric'],f"{row['mean_difference']:+.5f}")
        st.caption('Negative differences favor AO-LACCP for these four modeled outcomes. Positive differences favor the comparator.')
        st.download_button('Download matched dataset',d.to_csv(index=False),'matched_dataset.csv','text/csv',key='fc1_csv')
        st.download_button('Download reproducibility ZIP',bundle(r),'matched_dashboard_results.zip','application/zip',key='fc1_zip')
    with st.expander('Historical Experiment 1 — illustrative results only'):
        st.warning('These are the original predetermined distributions and unequal penalties. They are retained for historical traceability, not evidence of superiority or policy effectiveness.')
        h=historical_demo(case); st.dataframe(h.agg(['mean','std']).T)
        st.download_button('Download historical demonstration CSV',h.to_csv(index=False),'historical_demo.csv','text/csv',key='fc1_hist')


if __name__ == '__main__' and '--verify' in sys.argv:
    for case in SCENARIOS:
        r=dashboard_protocol(case)
        print(case, len(r['detail']),r['agreement'].to_string(index=False))
        print(r['statistics'][['contrast','metric','mean_difference']].to_string(index=False))
        if case == SCENARIOS[0]:
            with open('matched_dashboard_results.zip','wb') as f: f.write(bundle(r))
elif st is not None:
    if __name__ == '__main__':
        st.set_page_config(page_title='AO-LACCP Matched Dashboard',layout='wide')
    main()
