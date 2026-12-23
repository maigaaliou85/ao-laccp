"""AO-LACCP multi-agent research dashboard.

Self-contained revision of the supplied dashboard. The Experiment 1 view is
an illustrative interface demonstration, not a reconstruction of the historical
30-observation-per-approach experiment. The Experiment 2 view implements the
documented three decision policies and training configuration, with an
illustrative shared outcome simulator. It is NOT the archived formal experiment
or an independent validation of its results.

Run: streamlit run AO_LACCP_Multi_Agent_Revised.py
"""
import streamlit as st
import numpy as np
import pandas as pd
import plotly.graph_objects as go
import seaborn as sns
import matplotlib.pyplot as plt

ACTIONS = ("Monitor", "Mitigate", "Escalate")
STATES = ("Low", "Medium", "High")
POLICIES = ("Original fixed-threshold", "Matched deterministic", "AO-LACCP")
OUTCOMES = ("Modeled cyber risk", "Simulated latency (ms)", "Service impact", "Action cost")
CRYPTO = ["Hybrid", "PQC", "RSA"]
GOVERNANCE = ["ISO 27001", "NIST", "GDPR", "PCI DSS"]
# Documented training assumptions; transitions are independent of action.
TRANSITIONS = np.array([[.70, .25, .05], [.30, .50, .20], [.10, .40, .50]])
REWARDS = np.array([[10., -5., -5.], [-5., 20., -5.], [-5., -5., 30.]])
ACTION_COST = np.array([0., .12, .32])
CATEGORIES = ("benign", "brute force", "phishing", "data exfiltration", "MITM", "zero-day")
CATEGORY_PROBS = [.28, .18, .16, .14, .13, .11]
# Demonstration-only severity ranges, NOT archived experiment parameters.
SEVERITY_RANGES = {
    "benign": (.05, .30), "brute force": (.40, .85), "phishing": (.30, .75),
    "data exfiltration": (.65, 1.), "MITM": (.50, .90), "zero-day": (.70, 1.)
}
# Advisory suggestions only; no algorithm selection or policy enforcement.
ADVISORY = {
    "Normal": (["RSA"], ["ISO 27001"], "Review current approved cryptographic configuration and controls."),
    "Latency Spike": (["Hybrid"], ["ISO 27001"], "Assess cryptographic overhead and service constraints before any change."),
    "Adversarial Signal": (["Hybrid", "PQC"], ["NIST"], "Review threat response and cryptographic requirements; signals alone do not justify migration."),
    "Compliance Drift": ([], ["ISO 27001", "NIST", "GDPR", "PCI DSS"], "Review applicable policy requirements and control gaps."),
    "Combined Multi-Threat": (["Hybrid", "PQC"], ["NIST", "PCI DSS"], "Review combined risk, service constraints and applicable controls."),
    "Quantum Attack": (["PQC", "Hybrid"], ["GDPR", "NIST"], "Review quantum-related exposure and PQC transition planning; no quantum attack is detected or simulated."),
}
CONDITIONS = ("Normal", "Latency Spike", "Adversarial Signal", "Compliance Drift", "Combined Multi-Threat")


def clip(value):
    return float(np.clip(value, 0, 1))


def composite_score(risk, threat, severity):
    return clip(.55 * risk + .30 * threat + .15 * severity)


def risk_state(score):
    return 0 if score < .35 else 1 if score < .65 else 2


def train_q_table(seed):
    """Train once using the documented MDP; do not update during evaluation."""
    rng = np.random.default_rng(seed)
    q = np.zeros((3, 3))
    for _ in range(1500):
        state = int(rng.integers(3))
        for _ in range(20):
            action = int(rng.integers(3)) if rng.random() < .15 else int(np.argmax(q[state]))
            next_state = int(rng.choice(3, p=TRANSITIONS[state]))
            q[state, action] += .10 * (
                REWARDS[state, action] + .80 * np.max(q[next_state]) - q[state, action]
            )
            state = next_state
    q.setflags(write=False)
    return q


def select_actions(risk, threat, severity, q, threshold_shift=0.):
    score = composite_score(risk, threat, severity)
    state = risk_state(score)
    original = 2 if risk >= .72 + threshold_shift or threat >= .82 + threshold_shift else (
        1 if threat >= .58 + threshold_shift else 0
    )
    return score, state, (original, state, int(np.argmax(q[state])))


def weighted_beta_samples(prior, ai_score, pqc_score, samples, rng, weight=.5):
    """Original weighted-beta demonstration; NOT a validated Bayesian posterior."""
    draws = rng.beta(ai_score * 10 + 1, (1 - ai_score) * 10 + 1, samples)
    draws *= rng.beta(pqc_score * 10 + 1, (1 - pqc_score) * 10 + 1, samples)
    return np.clip(prior * (1 - weight) + draws * weight, 0, 1)


def advisory(condition, crypto_override, policy_override):
    crypto, policy, reason = ADVISORY[condition]
    # Override each dimension independently without changing historical records.
    return (list(crypto_override or crypto), list(policy_override or policy),
            ("User advisory preference applied. " if crypto_override or policy_override else "") + reason)


def generate_incident(rng, category_choice, condition):
    """Illustrative input generator, not the archived formal generator."""
    category = str(rng.choice(CATEGORIES, p=CATEGORY_PROBS)) if category_choice == "Mixed" else category_choice
    severity = float(rng.uniform(*SEVERITY_RANGES[category]))
    risk = clip(.45 * severity + .25 * rng.beta(2, 2.2) + .15)
    threat = clip(.72 * severity + rng.normal(0, .12))
    workload = float(rng.uniform(.2, .9))
    network = float(rng.uniform(.2, .85))
    capacity = float(rng.uniform(.65, 1.))
    # These condition overlays are ADDITIONAL demonstration settings.
    if condition in ("Latency Spike", "Combined Multi-Threat"):
        network = clip(network + .20)
        workload = clip(workload + .15)
    if condition in ("Adversarial Signal", "Combined Multi-Threat"):
        threat = clip(threat + .20)
    # Compliance Drift is advisory context only; no invented regulatory score.
    return dict(category=category, risk=risk, threat=threat, severity=severity,
                workload=workload, network=network, capacity=capacity,
                network_noise=float(rng.normal(0, .1)),
                disturbance=float(rng.normal(0, .02)))


def shared_outcome(x, action, effectiveness, overhead):
    """Identical calculation for EVERY policy on the same incident.

    Core equation structure follows Experiment 2. Action effectiveness and
    latency overhead are explicitly configurable demonstration assumptions;
    this function is not claimed to reproduce the archived results.
    """
    idx = int(action)
    cost = float(ACTION_COST[idx])
    residual = x["threat"] * (1 - effectiveness[idx])
    risk = clip(.48 * x["risk"] + .44 * residual + x["disturbance"])
    latency = max(1., 35 + 85*x["network"] + 42*x["workload"]
                  + 18*(1/max(x["capacity"], .50) - 1)
                  + 2.5*x["network_noise"] + overhead[idx] + 18*cost)
    impact = clip(.10*x["workload"] + .42*cost
                  + .10*max(0., x["network"] - x["capacity"]))
    return dict(zip(OUTCOMES, (risk, latency, impact, cost)))


def evaluation_rows(x, q, effectiveness, overhead, shift=0.):
    score, state, actions = select_actions(x["risk"], x["threat"], x["severity"], q, shift)
    return [
        {"Policy": policy, "Composite score": score, "State": STATES[state],
         "Action": ACTIONS[action], **shared_outcome(x, action, effectiveness, overhead)}
        for policy, action in zip(POLICIES, actions)
    ]


def simulate_comparison(agents, iterations, seed, q, category, condition, effectiveness, overhead, shift):
    rng = np.random.default_rng(seed)
    records, incidents = [], {}
    for agent in range(1, agents + 1):
        for iteration in range(1, iterations + 1):
            x = generate_incident(rng, category, condition)
            incidents[(agent, iteration)] = x
            for row in evaluation_rows(x, q, effectiveness, overhead, shift):
                records.append({"Agent": agent, "Iteration": iteration,
                                "Scenario category": x["category"], **row})
    return pd.DataFrame(records), incidents


def heatmap(matrix, title, hover=None):
    fig = go.Figure(go.Heatmap(
        z=matrix.to_numpy(), x=matrix.columns.tolist(),
        y=[f"Agent {a}" for a in matrix.index], zmin=0, zmax=1,
        text=hover, hovertemplate=("%{text}<extra></extra>" if hover is not None
                                  else "%{y}<br>Iteration %{x}<br>Risk %{z:.4f}<extra></extra>"),
        colorscale=[[0, "#90ee90"], [.5, "#ffa500"], [1, "#ff4c4c"]],
        colorbar={"title": "Risk"}
    ))
    fig.update_layout(title=title, xaxis_title="Iteration", yaxis_title="Agent",
                      yaxis={"autorange": "reversed"}, height=max(330, 120 + len(matrix)*34),
                      margin=dict(l=10, r=10, t=50, b=10))
    st.plotly_chart(fig, use_container_width=True)


def show_advisory(condition, crypto, policy, key):
    default_crypto, default_policy, reason = advisory(condition, crypto, policy)
    st.markdown("**Cryptographic and governance advisory (not executed)**")
    chosen_crypto = st.multiselect("Cryptographic options to review", CRYPTO,
                                  default=default_crypto, key=f"crypto_{key}")
    chosen_policy = st.multiselect("Standards / policies to review", GOVERNANCE,
                                  default=default_policy, key=f"policy_{key}")
    st.info(reason)
    st.caption("Selected preferences do not alter the policy, Q-table, simulator outcomes, or saved observations. "
               "No live cryptographic switching, Zero Trust enforcement, or compliance certification is demonstrated.")
    return chosen_crypto, chosen_policy


def main():
    # The parent dashboard configures the page when this file is loaded as a module.
    if __name__ == "__main__":
        st.set_page_config(page_title="AO-LACCP Multi-Agent Dashboard", layout="wide")
    st.title("AO-LACCP: AI-Orchestrated Latency-Aware Cryptographic Control Plane")
    st.caption("Doctoral research demonstration | Synthetic inputs | Advisory recommendations")
    st.sidebar.header("Simulation settings")
    mode = st.sidebar.radio("Evaluation view", ["Experiment 1 — Demonstration", "Experiment 2 — Three-policy comparison"],
                            index=1)
    demo = mode.startswith("Experiment 1")
    num_agents = st.sidebar.slider("Number of demonstration agents", 1, 10, 5)
    iterations = st.sidebar.slider("Iterations per agent", 1, 20, 10)
    seed = int(st.sidebar.number_input("Demonstration seed", min_value=0, max_value=2**32-1,
                                      value=20261017, step=1))
    condition = st.sidebar.selectbox("Operational condition (demonstration)",
                                     list(CONDITIONS) + (["Quantum Attack"] if demo else []))
    st.sidebar.header("Advisory preferences")
    crypto = st.sidebar.multiselect("Cryptographic preferences (optional)", CRYPTO)
    policy = st.sidebar.multiselect("Governance preferences (optional)", GOVERNANCE)

    if demo:
        st.header("Experiment 1: preliminary demonstration")
        st.warning("The historical Experiment 1 used separately configured synthetic distributions (30 observations "
                   "per approach). It is not evidence of comparative superiority. This interactive panel preserves "
                   "the supplied weighted-beta sampling mechanism; it does not reconstruct that historical experiment.")
        num_samples = st.sidebar.slider("Illustrative samples per iteration", 100, 5000, 1000)
        epsilon = st.sidebar.slider("Mean-change tolerance", .0001, .01, .001, step=.0001, format="%.4f")
        ai_default = st.sidebar.slider("Illustrative AI input", 0., 1., .6 if condition == "Normal" else .5)
        pqc_default = st.sidebar.slider("Illustrative PQC input", 0., 1., .7 if condition == "Normal" else .6)
        config = ("demo", num_agents, iterations, seed, condition, num_samples, ai_default, pqc_default, epsilon)
        run_clicked = st.sidebar.button("Run demonstration", type="primary", key="run_demo")
        previous = st.session_state.get("demo_result")
        if run_clicked or previous is None or previous[0] != config:
            rng = np.random.default_rng(seed)
            history = {}
            for agent in range(1, num_agents + 1):
                prior = .5
                for iteration in range(1, iterations + 1):
                    samples = weighted_beta_samples(prior, ai_default, pqc_default, num_samples, rng)
                    history[(agent, iteration)] = samples
                    prior = float(samples.mean())
            st.session_state["demo_result"] = (config, history)
        result = st.session_state.get("demo_result")
        if result is None or result[0] != config:
            st.info("Select your settings and click Run demonstration. Changing settings requires a new run.")
            return
        history = result[1]
        means = pd.DataFrame([{"Agent": a, "Iteration": i, "Mean illustrative score": float(v.mean())}
                              for (a,i),v in history.items()])
        stable = iterations > 1 and all(abs(history[(a, iterations)].mean() -
                                            history[(a, iterations-1)].mean()) < epsilon
                                        for a in range(1, num_agents+1))
        st.write(f"Agents: {num_agents} | Iterations per agent: {iterations} | Last-step mean-change tolerance met: "
                 f"{'Yes' if stable else 'No' if iterations > 1 else 'Not assessable'}")
        st.caption("A small last-step change is not proof of Bayesian convergence, learning, or risk reduction.")
        heatmap(means.pivot(index="Agent", columns="Iteration", values="Mean illustrative score"),
                "Illustrative weighted-beta scores")
        st.subheader("Agent-specific what-if")
        a = st.selectbox("Agent", range(1, num_agents+1), key="demo_agent")
        i = st.selectbox("Iteration", range(1, iterations+1), key="demo_iter")
        base = history[(a,i)]
        ai = st.slider("What-if AI input", 0., 1., ai_default, key=f"demo_ai_{a}_{i}")
        pqc = st.slider("What-if PQC input", 0., 1., pqc_default, key=f"demo_pqc_{a}_{i}")
        rng = np.random.default_rng(np.random.SeedSequence([seed, a, i, 1]))
        whatif = weighted_beta_samples(float(base.mean()), ai, pqc, num_samples, rng)
        fig, ax = plt.subplots(figsize=(7, 2.6))
        sns.histplot(whatif, bins=30, color="skyblue", ax=ax)
        ax.axvline(whatif.mean(), color="darkred", linestyle="--", label=f"Mean: {whatif.mean():.4f}")
        ax.set(xlabel="Illustrative score", ylabel="Frequency", xlim=(0,1))
        ax.legend()
        st.pyplot(fig, use_container_width=True)
        plt.close(fig)
        show_advisory(condition, crypto, policy, f"demo_{a}_{i}_{condition}_{crypto}_{policy}")
        st.subheader("Final demonstration observations")
        st.dataframe(means[means["Iteration"] == iterations], hide_index=True, use_container_width=True)
        st.caption("These scores are exploratory weighted-beta outputs, not the modeled cyber risk used in Experiment 2.")

    else:
        st.header("Experiment 2: controlled three-policy logic")
        st.info("Formal study design: 40 independent runs × 200 scenarios = 8,000 matched scenarios "
                "and 24,000 policy records. This dashboard is a smaller interactive demonstration, not the formal dataset.")
        st.sidebar.header("Illustrative comparison parameters")
        category = st.sidebar.selectbox("Incident category", ["Mixed", *CATEGORIES])
        shift = st.sidebar.select_slider("Original threshold adjustment", options=[-.05, 0., .05], value=0.)
        st.sidebar.caption("The following defaults are illustrative, not verified archival simulator parameters.")
        mit_eff = st.sidebar.slider("Mitigate threat reduction", 0., 1., .35, step=.05)
        esc_eff = st.sidebar.slider("Escalate threat reduction", mit_eff, 1., max(.70, mit_eff), step=.05) if mit_eff < 1 else 1.
        mit_ms = st.sidebar.slider("Mitigate overhead (ms)", 0., 30., 4., step=1.)
        esc_ms = st.sidebar.slider("Escalate overhead (ms)", mit_ms, 60., max(10., mit_ms), step=1.)
        effectiveness = (0., mit_eff, esc_eff)
        overhead = (0., mit_ms, esc_ms)
        config = ("comparison", num_agents, iterations, seed, condition, category, shift, effectiveness, overhead)
        run_clicked = st.sidebar.button("Run matched comparison", type="primary", key="run_comparison")
        previous = st.session_state.get("comparison_result")
        if run_clicked or previous is None or previous[0] != config:
            # Separate reproducible training and evaluation random streams.
            train_ss, test_ss = np.random.SeedSequence(seed).spawn(2)
            q = train_q_table(train_ss)
            df, incidents = simulate_comparison(num_agents, iterations, test_ss, q, category, condition,
                                                effectiveness, overhead, shift)
            st.session_state["comparison_result"] = (config, q, df, incidents)
        result = st.session_state.get("comparison_result")
        if result is None or result[0] != config:
            st.info("Select settings and click Run matched comparison. Changing settings requires a new run.")
            return
        _, q, df, incidents = result
        st.subheader("Frozen trained policy")
        st.dataframe(pd.DataFrame(q, index=STATES, columns=ACTIONS), use_container_width=True)
        st.write("Greedy mapping: " + " | ".join(f"{s} → {ACTIONS[int(np.argmax(q[j]))]}" for j,s in enumerate(STATES)))
        st.caption("1,500 episodes × 20 steps; α=.10, γ=.80, ε=.15. Rewards favor state-matched actions; "
                   "they do not directly optimize latency, service impact or action cost. Q-values are not changed during evaluation.")

        st.subheader("Matched-input integrity and comparison")
        paired = df.pivot(index=["Agent","Iteration"], columns="Policy", values=["Action", *OUTCOMES])
        n = num_agents * iterations
        unique = not df.duplicated(["Agent","Iteration","Policy"]).any()
        complete = len(paired) == n and len(df) == 3*n and not paired.isna().any().any()
        same_actions = paired[("Action", POLICIES[1])].eq(paired[("Action", POLICIES[2])])
        same_outcomes = all(np.array_equal(paired[(metric, POLICIES[1])].to_numpy(),
                                          paired[(metric, POLICIES[2])].to_numpy()) for metric in OUTCOMES)
        c1,c2,c3 = st.columns(3)
        c1.metric("Matched incidents", n)
        c2.metric("Policy records", len(df))
        c3.metric("AO / matched action agreement", f"{same_actions.mean():.1%}")
        st.write(f"Unique, complete matched triples: {'Yes' if unique and complete else 'No'} | "
                 f"AO / matched outcomes identical: {'Yes' if same_outcomes else 'No'}")
        means = df.groupby("Policy")[list(OUTCOMES)].mean().reindex(POLICIES)
        differences = pd.DataFrame([means.loc[POLICIES[2]] - means.loc[POLICIES[0]],
                                    means.loc[POLICIES[2]] - means.loc[POLICIES[1]]],
                                   index=["AO minus original", "AO minus matched"])
        st.subheader("Four modeled outcomes")
        st.dataframe(means.round(5), use_container_width=True)
        st.dataframe(differences.round(5), use_container_width=True)
        st.caption("Descriptive demonstration results only. No significance tests are computed from these agent observations. "
                   "The formal study used 40 independent paired run-level differences.")

        st.subheader("Decision mechanism")
        counts = pd.crosstab(df["Policy"], df["Action"]).reindex(index=POLICIES, columns=ACTIONS, fill_value=0)
        st.bar_chart(counts)
        st.write("If learned and matched policies choose identical actions, the shared outcome function must return identical "
                 "outcomes. With action-independent transitions, the optimal action maximizes immediate reward within each state.")
        st.subheader("Interactive multi-agent heatmap")
        selected_policy = st.selectbox("Policy to display", POLICIES, index=2)
        selected = df[df["Policy"] == selected_policy]
        matrix = selected.pivot(index="Agent", columns="Iteration", values=OUTCOMES[0])
        hover_rows = selected.pivot(index="Agent", columns="Iteration", values="Action")
        hover = [[f"Agent {a}<br>Iteration {i}<br>Risk: {matrix.loc[a,i]:.4f}<br>Action: {hover_rows.loc[a,i]}"
                  for i in matrix.columns] for a in matrix.index]
        heatmap(matrix, f"Modeled cyber risk — {selected_policy}", hover)

        st.subheader("Agent-specific what-if analysis")
        a = st.selectbox("Agent", range(1, num_agents+1), key="exp2_agent")
        i = st.selectbox("Iteration", range(1, iterations+1), key="exp2_iter")
        x = incidents[(a,i)].copy()
        st.write(f"Incident category: {x['category']}. All policies receive the same edited inputs.")
        whatif_key = f"{seed}_{condition}_{category}_{iterations}_{a}_{i}"
        x["risk"] = st.slider("Initial risk (R)", 0., 1., x["risk"], key=f"r_{whatif_key}")
        x["threat"] = st.slider("Threat signal (T)", 0., 1., x["threat"], key=f"t_{whatif_key}")
        x["severity"] = st.slider("Severity (V)", 0., 1., x["severity"], key=f"v_{whatif_key}")
        x["network"] = st.slider("Network load", 0., 1., x["network"], key=f"net_{whatif_key}")
        x["workload"] = st.slider("Workload", 0., 1., x["workload"], key=f"work_{whatif_key}")
        comparison = pd.DataFrame(evaluation_rows(x, q, effectiveness, overhead, shift))
        st.dataframe(comparison, hide_index=True, use_container_width=True)
        st.caption("What-if edits neither replace recorded incidents nor retrain the Q-table. "
                   "The selected security actions represent modeled monitoring, rate limiting and isolation.")
        show_advisory(condition, crypto, policy, f"exp2_{a}_{i}_{condition}_{crypto}_{policy}")
        st.subheader("Final iteration results across agents")
        st.dataframe(df[df["Iteration"] == iterations], hide_index=True, use_container_width=True)
        st.download_button("Download demonstration records (CSV)", df.to_csv(index=False).encode("utf-8"),
                           "ao_laccp_dashboard_demonstration.csv", "text/csv")

    st.markdown("---")
    st.markdown("**Design Science Research evaluation boundary:** The dashboard demonstrates selected decision-support "
                "mechanisms and advisory concepts. It is not a production control plane, a live threat detector, "
                "a compliance audit, or additional formal dissertation evidence.")


# Render both when executed directly and when dynamically loaded by dashboard.py.
main()
