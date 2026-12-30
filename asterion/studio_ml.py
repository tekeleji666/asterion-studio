"""Small dependency-free estimators available to generated code in the isolated runtime."""

import json
import math
import random
from collections import Counter


def data():
    """Read the train rows, train labels, and unlabeled validation rows."""
    with open("/input/data.json", encoding="utf8") as f:
        d = json.load(f)
    return d["train"], d["labels"], d["test"]


def encode(train, test, columns=None, category_limit=8):
    """Fit numeric imputation, scaling and one-hot encoders on training rows only."""
    rows = train + test
    out = [[] for _ in rows]
    for key in columns or train[0]:
        seen = [r.get(key, "") for r in train if r.get(key, "") != ""]
        if not seen:
            continue
        try:
            values = [float(v) for v in seen]
            if not all(math.isfinite(x) for x in values):
                raise ValueError()
        except (ValueError, TypeError):
            levels = [v for v, _ in Counter(seen).most_common(category_limit)]
            for dst, row in zip(out, rows):
                dst.extend(int(row.get(key) == level) for level in levels)
        else:
            mu = sum(values) / len(values)
            scale = math.sqrt(sum((x - mu) ** 2 for x in values) / len(values)) or 1
            for dst, row in zip(out, rows):
                try:
                    x = float(row.get(key))
                except (TypeError, ValueError):
                    x = mu
                dst.append(max(-10, min(10, (x - mu) / scale)) if math.isfinite(x) else 0.0)
    if not out or not 1 <= len(out[0]) <= 128:
        raise ValueError("Select between 1 and 128 encoded columns")
    return {"train": out[: len(train)], "test": out[len(train) :]}


def features():
    with open("features.json", encoding="utf8") as f:
        d = json.load(f)
    return d["train"], data()[1], d["test"]


def linear(x, y, test, *, binary=True, epochs=80, rate=0.2, l2=0.001):
    """Batch gradient descent with L2 regularization. Returns probabilities for binary data."""
    weights = [0.0] * len(x[0])
    intercept = 0.0 if binary else sum(y) / len(y)

    def predict(row):
        z = sum(a * b for a, b in zip(row, weights)) + intercept
        return 1 / (1 + math.exp(-max(-36, min(36, z)))) if binary else z

    for i in range(epochs):
        gradients = [0.0] * len(weights)
        bias = 0.0
        for row, truth in zip(x, y):
            diff = predict(row) - truth
            bias += diff
            for j, v in enumerate(row):
                gradients[j] += v * diff
        step = rate / math.sqrt(1 + i * 0.04)
        intercept -= step * bias / len(x)
        for j, g in enumerate(gradients):
            weights[j] -= step * (g / len(x) + l2 * weights[j])
    return [predict(row) for row in test]


def neighbors(x, y, test, *, k=5):
    import heapq

    return [
        sum(
            t
            for _, t in heapq.nsmallest(
                k, ((math.dist(row, r), t) for r, t in zip(x, y)), key=lambda pair: pair[0]
            )
        )
        / min(len(y), k)
        for row in test
    ]


def forest(x, y, test, *, trees=24, depth=6, leaf=2, seed=17):
    """Bootstrap randomized regression trees. The mean of binary targets is a probability."""
    rng = random.Random(seed)
    width = len(x[0])

    def grow(ids, d):
        avg = sum(y[i] for i in ids) / len(ids)
        if d <= 0 or len(ids) < 2 * leaf or all(y[i] == y[ids[0]] for i in ids):
            return avg
        best = 0
        node = None
        for col in rng.sample(range(width), max(1, int(math.sqrt(width)))):
            levels = [x[i][col] for i in ids]
            lo, hi = min(levels), max(levels)
            if lo == hi:
                continue
            for _ in range(3):
                threshold = rng.uniform(lo, hi)
                left = [i for i in ids if x[i][col] <= threshold]
                right = [i for i in ids if x[i][col] > threshold]
                if min(len(left), len(right)) < leaf:
                    continue
                delta = sum(y[i] for i in left) / len(left) - avg
                gain = delta * delta * len(left) / len(right)
                if gain > best:
                    best = gain
                    node = col, threshold, left, right
        if not node:
            return avg
        col, th, left, right = node
        return col, th, grow(left, d - 1), grow(right, d - 1)

    def predict(node, row):
        while isinstance(node, tuple):
            col, th, left, right = node
            node = left if row[col] <= th else right
        return node

    means = [0.0] * len(test)
    for _ in range(trees):
        tree = grow(rng.choices(range(len(y)), k=len(y)), depth)
        for j, row in enumerate(test):
            means[j] += predict(tree, row)
    return [v / trees for v in means]


def combine(weights=None):
    with open("models.json", encoding="utf8") as f:
        models = json.load(f)["models"]
    if weights is None:
        weights = [1] * len(models)
    if len(weights) != len(models) or not sum(weights):
        raise ValueError("Supply one weight per model with nonzero total")
    return [sum(a * b for a, b in zip(row, weights)) / sum(weights) for row in zip(*models)]
