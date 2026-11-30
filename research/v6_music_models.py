"""Shared, deterministic statistical and small neural baselines for offline studies."""
import warnings

import numpy as np
from sklearn.exceptions import ConvergenceWarning
from sklearn.linear_model import LogisticRegression
from sklearn.neural_network import MLPClassifier
from sklearn.preprocessing import StandardScaler


def fit_rankers(features, positive, seed):
    rng = np.random.default_rng(seed)
    yes = np.flatnonzero(positive)
    no = np.flatnonzero(~positive)
    if not len(yes) or not len(no):
        raise ValueError("Expected labelled examples for both classes")
    selected = rng.permutation(np.r_[yes, rng.choice(no, min(len(no), 3 * len(yes)), replace=False)])
    scaler = StandardScaler().fit(features[selected])
    training = scaler.transform(features[selected])
    linear = LogisticRegression(random_state=seed, max_iter=300).fit(training, positive[selected])
    neural = MLPClassifier(hidden_layer_sizes=(32, 16), random_state=seed, max_iter=120)
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always", ConvergenceWarning)
        neural.fit(training, positive[selected])
    return scaler, linear, neural, {
        "fitExamples": int(len(selected)),
        "mlpIterations": neural.n_iter_,
        "mlpConverged": not any(issubclass(w.category, ConvergenceWarning) for w in caught),
    }


def scores(features, rule, fitted):
    scaler, linear, neural, _ = fitted
    scaled = scaler.transform(features)
    learned = neural.predict_proba(scaled)[:, 1]
    return {"rule": rule, "logistic": linear.predict_proba(scaled)[:, 1],
            "mlp": learned, "hybrid": .7 * learned + .3 * rule}
