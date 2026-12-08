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

def main():
    st.title('AO-LACCP — Experiment 2: matched policy evaluation')
    st.warning('Synthetic evaluation only. Thresholds, state weights, rewards, transitions and outcome effects are illustrative assumptions, not validated banking parameters. No superiority is presumed.')
    st.markdown('**Primary contrast:** AO-LACCP versus matched deterministic policy. Both use the same state score and boundaries. The original baseline is retained as a secondary reference, not a validated industry standard. Its thresholds are inherited assumptions; lower and higher alternatives are stress-tested, not calibrated. The deterministic mapping is specified by increasing response intensity and matches the reward-maximizing actions; it is not fitted to test results.')
    st.markdown('**Structural limitation:** transitions are action-independent. The Bellman future-value term is identical for all actions in a state; maximizing immediate reward is therefore optimal in this declared model. A frozen greedy Q-table is itself deterministic. Training uses simulated state transitions, not held-out scenario records.')
    seed=int(st.number_input('Seed',0,2000000000,20261017)); n=int(st.number_input('Runs',10,200,40)); k=int(st.number_input('Scenarios per run',25,2000,200)); ep=int(st.number_input('Episodes',100,10000,1500)); steps=int(st.number_input('Steps',5,100,20)); alpha=st.slider('Alpha',.01,1.,.1); gamma=st.slider('Gamma',0.,.99,.8); epsilon=st.slider('Epsilon',.01,1.,.15)
    upload=st.file_uploader('Optional documented action-effect calibration CSV',type=['csv']); calibration={}; valid=True
    if upload is not None:
        try:
            calibration,table,note=parse_action_calibration(upload); st.dataframe(table); st.caption(note)
        except Exception as e: st.error(str(e)); valid=False
    if st.button('Run three-policy evaluation',disabled=not valid):
        with st.spinner('Training and evaluating matched scenarios'):
            st.session_state['matched_v2_result']=run_protocol(seed,n,k,ep,steps,alpha,gamma,epsilon,calibration)
    if 'matched_v2_result' not in st.session_state: return
    result=st.session_state['matched_v2_result']; c=result['config']; d=result['detail']; st.caption('All results below refer to the last executed configuration, not unsubmitted widget changes.')
    st.json(c)
    st.success(f"Pairing checks passed: {len(d):,} policy observations; {c['n_runs']} independent runs conditional on one frozen Q-table.")
    for name in ['q_table','policy_audit','agreement','descriptive','statistics','action_counts','run_differences']:
        st.subheader(name.replace('_',' ').title()); st.dataframe(result[name],use_container_width=True)
    st.caption('Negative differences favor the first named policy for all four outcomes. Undefined tests are not evidence of statistical equivalence. Exact action agreement is a direct behavioral finding for these scenarios.')
    for m in METRICS:
        fig,ax=plt.subplots(figsize=(8,3)); per=d.groupby(['run_id','policy'])[m].mean().unstack(); compatible_boxplot(ax,[per[p] for p in POLICIES],list(POLICIES),showmeans=True); ax.set_ylabel(m); fig.tight_layout(); st.pyplot(fig); plt.close(fig)
        sub=result['statistics'].query('metric == @m'); fig,ax=plt.subplots(figsize=(8,3)); y=np.arange(len(sub)); ax.errorbar(sub.mean_difference,y,xerr=np.maximum(0,np.array([sub.mean_difference-sub.ci_low,sub.ci_high-sub.mean_difference])),fmt='o',capsize=4); ax.set_yticks(y); ax.set_yticklabels(sub.contrast); ax.axvline(0,ls='--'); ax.set_xlabel(m+' (95% run-level t CI)'); fig.tight_layout(); st.pyplot(fig); plt.close(fig)
    if st.button('Run matched sensitivity analysis (9 conditions)'):
        with st.spinner('Running sensitivity with identical test seeds and sample sizes'):
            result['sensitivity']=sensitivity(c)
    if 'sensitivity' in result: st.dataframe(result['sensitivity'])
    st.download_button(
        label="Download complete reproducibility ZIP",
        data=bundle(result),
        file_name="ao_laccp_revised_results.zip",
        mime="application/zip",
    )
    for name in ['detail','statistics','paired']:
        st.download_button('Download '+name+' CSV',result[name].to_csv(index=False),name+'.csv','text/csv')
    with st.expander('Supplementary cryptographic benchmark (not part of policy inference)'):
        if st.button('Execute RSA/ECDSA benchmark'):
            trace,summary,note=benchmark_real_crypto_switching(c['seed']+404001); st.session_state['matched_crypto']=(trace,summary,note)
        if 'matched_crypto' in st.session_state:
            trace,summary,note=st.session_state['matched_crypto']; st.caption(note); st.dataframe(summary); st.download_button('Download crypto trace',trace.to_csv(index=False),'crypto_trace.csv')

if __name__ == '__main__' and '--verify' in sys.argv:
    result=run_protocol(); print(result['policy_audit'].to_string(index=False)); print(result['agreement'].to_string(index=False)); print(result['statistics'][['contrast','metric','mean_difference','status']].to_string(index=False)); open('ao_laccp_verified_results.zip','wb').write(bundle(result))
elif st is not None:
    if __name__ == '__main__': st.set_page_config(page_title='AO-LACCP Experiment 2',layout='wide')
    main()
