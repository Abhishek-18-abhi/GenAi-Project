"""Train & rigorously evaluate PaperLens's Sentence Rhetorical Role Classifier.

Rebuilt on >=1,000 real scientific sentences (`backend/eval/data/rhetorical_sentences.jsonl`):
    - 1,000 author-labeled scientific abstract sentences (PubMed 20k RCT dev set)
    - 250 real structural/reference/table/caption lines extracted from public PDFs (`noise`)
    classes: overview | finding | method | definition | noise

Evaluation protocol (leak-free):
    - Group-aware stratified 70% Train / 15% Validation / 15% Held-Out Test split (grouped by doc/abstract)
    - 5-fold group-stratified cross-validation (mean +/- std accuracy & macro-F1)
    - Baselines compared on the exact same Held-Out Test split:
        1) Majority Class baseline
        2) Pure-Python Unigram+Bigram TF-IDF + L2 Logistic Regression baseline
        3) PaperLens 20-Feature Softmax Classifier -> `backend/app/services/trained_weights.json`
    - Full 5x5 confusion matrix + per-class P/R/F1 -> `backend/eval/model_training_metrics.json`

Usage:
    python ml_finetuning/train_paperlens_model.py
"""

import argparse
from collections import Counter
import json
import math
from pathlib import Path
import random
import re
import sys

ROOT_DIR = Path(__file__).resolve().parents[1]
BACKEND_DIR = ROOT_DIR / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.services.nlp_engine import ROLE_CLASSES, extract_sentence_features  # noqa: E402

DEFAULT_DATASET_PATH = BACKEND_DIR / "eval" / "data" / "rhetorical_sentences.jsonl"


def _load_jsonl_dataset(path: Path) -> list[dict]:
    if not path.exists():
        raise FileNotFoundError(f"Dataset not found: {path}")
    valid_labels = set(ROLE_CLASSES)
    rows: list[dict] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        obj = json.loads(line)
        label = str(obj.get("label", "")).strip()
        text = str(obj.get("text", "")).strip()
        if label in valid_labels and text:
            rows.append(
                {
                    "text": text,
                    "rel_pos": float(obj.get("rel_pos", 0.5)),
                    "page_number": int(obj.get("page_number", 1)),
                    "label": label,
                    "group": str(obj.get("group") or text[:40]),
                    "source": str(obj.get("source") or ""),
                }
            )
    return rows


def _softmax(logits: list[float]) -> list[float]:
    m = max(logits)
    exps = [math.exp(v - m) for v in logits]
    denom = sum(exps) or 1.0
    return [e / denom for e in exps]


def _group_stratified_split(
    rows: list[dict], seed: int = 42, train_ratio: float = 0.70, val_ratio: float = 0.15
) -> tuple[list[dict], list[dict], list[dict]]:
    """Split groups cleanly across train/val/test preserving target split sizes & class balance."""
    rng = random.Random(seed)
    groups: dict[str, list[dict]] = {}
    for r in rows:
        groups.setdefault(r["group"], []).append(r)

    grp_items = list(groups.items())
    rng.shuffle(grp_items)
    # Sort largest groups first slightly helps balance while preserving randomized tie-breaking
    target_ratios = {"train": train_ratio, "val": val_ratio, "test": max(0.05, 1.0 - train_ratio - val_ratio)}
    total_per_cls = Counter(r["label"] for r in rows)

    buckets: dict[str, list[dict]] = {"train": [], "val": [], "test": []}
    cls_counts: dict[str, Counter] = {b: Counter() for b in buckets}

    for _, items in grp_items:
        # Score each split by worst class deficit relative to target ratio
        best_bucket = "train"
        best_score = -1e9
        grp_cls = Counter(it["label"] for it in items)
        for bname, ratio in target_ratios.items():
            # Reward assigning to split where needed classes are most under-represented
            need = 0.0
            for c, cnt in grp_cls.items():
                target_c = total_per_cls[c] * ratio
                need += ((target_c - cls_counts[bname][c]) / max(target_c, 1.0)) * cnt
            if need > best_score:
                best_score = need
                best_bucket = bname
        buckets[best_bucket].extend(items)
        cls_counts[best_bucket].update(grp_cls)

    return buckets["train"], buckets["val"], buckets["test"]


def _kfold_split(rows: list[dict], k: int = 5, seed: int = 42) -> list[list[dict]]:
    """Create k group-aware stratified folds."""
    rng = random.Random(seed)
    folds: list[list[dict]] = [[] for _ in range(k)]
    group_to_fold: dict[str, int] = {}
    for cls in ROLE_CLASSES:
        cls_items = [r for r in rows if r["label"] == cls]
        rng.shuffle(cls_items)
        for idx, item in enumerate(cls_items):
            grp = item["group"]
            if grp not in group_to_fold:
                group_to_fold[grp] = idx % k
            folds[group_to_fold[grp]].append(item)
    return folds


def _to_feature_samples(rows: list[dict]) -> list[tuple[list[float], int]]:
    c2i = {c: i for i, c in enumerate(ROLE_CLASSES)}
    return [
        (
            extract_sentence_features(r["text"], rel_pos=r["rel_pos"], page_number=r["page_number"]),
            c2i[r["label"]],
        )
        for r in rows
    ]


def train_softmax_classifier(
    samples: list[tuple[list[float], int]],
    num_classes: int,
    epochs: int = 85,
    lr: float = 0.08,
    l2: float = 0.01,
    seed: int = 42,
) -> dict:
    """Train standardized L2-regularized multinomial logistic regression via pure Python SGD."""
    rng = random.Random(seed)
    n_features = len(samples[0][0])

    means = [sum(x[j] for x, _ in samples) / len(samples) for j in range(n_features)]
    stds = []
    for j in range(n_features):
        var = sum((x[j] - means[j]) ** 2 for x, _ in samples) / len(samples)
        stds.append(math.sqrt(var) if var > 1e-8 else 1.0)

    normed = [([(x[j] - means[j]) / stds[j] for j in range(n_features)], y) for x, y in samples]
    weights = [[0.0] * n_features for _ in range(num_classes)]
    biases = [0.0] * num_classes
    v_w = [[0.0] * n_features for _ in range(num_classes)]
    v_b = [0.0] * num_classes
    momentum = 0.85

    for epoch in range(epochs):
        rng.shuffle(normed)
        step_lr = lr / (1.0 + 0.004 * epoch)
        for x, y in normed:
            logits = [
                sum(weights[c][j] * x[j] for j in range(n_features)) + biases[c]
                for c in range(num_classes)
            ]
            probs = _softmax(logits)
            for c in range(num_classes):
                err = probs[c] - (1.0 if c == y else 0.0)
                v_b[c] = momentum * v_b[c] - step_lr * err
                biases[c] += v_b[c]
                for j in range(n_features):
                    grad = err * x[j] + l2 * weights[c][j]
                    v_w[c][j] = momentum * v_w[c][j] - step_lr * grad
                    weights[c][j] += v_w[c][j]

    return {
        "means": [round(m, 6) for m in means],
        "stds": [round(s, 6) for s in stds],
        "weights": [[round(w, 6) for w in row] for row in weights],
        "biases": [round(b, 6) for b in biases],
    }


def _score_predictions(
    y_true: list[int], y_pred: list[int], class_names: tuple[str, ...]
) -> dict:
    num_classes = len(class_names)
    cm = [[0] * num_classes for _ in range(num_classes)]
    for yt, yp in zip(y_true, y_pred):
        cm[yt][yp] += 1

    per_class = {}
    f1s: list[float] = []
    correct = sum(1 for yt, yp in zip(y_true, y_pred) if yt == yp)
    for idx, cls in enumerate(class_names):
        tp = cm[idx][idx]
        fp = sum(cm[r][idx] for r in range(num_classes) if r != idx)
        fn = sum(cm[idx][c] for c in range(num_classes) if c != idx)
        prec = tp / max(tp + fp, 1)
        rec = tp / max(tp + fn, 1)
        f1 = (2 * prec * rec / (prec + rec)) if (prec + rec) > 0 else 0.0
        f1s.append(f1)
        per_class[cls] = {
            "precision": round(prec, 4),
            "recall": round(rec, 4),
            "f1": round(f1, 4),
            "support": sum(cm[idx]),
        }

    return {
        "samples": len(y_true),
        "accuracy": round(correct / max(len(y_true), 1), 4),
        "macro_f1": round(sum(f1s) / max(len(f1s), 1), 4),
        "per_class": per_class,
        "confusion_matrix": {
            "labels": list(class_names),
            "matrix": cm,
        },
    }


def evaluate_softmax(
    model_params: dict, samples: list[tuple[list[float], int]], class_names: tuple[str, ...]
) -> dict:
    num_classes = len(class_names)
    means = model_params["means"]
    stds = model_params["stds"]
    weights = model_params["weights"]
    biases = model_params["biases"]

    y_true: list[int] = []
    y_pred: list[int] = []
    for x, y in samples:
        nx = [(x[j] - means[j]) / stds[j] for j in range(len(x))]
        logits = [
            sum(weights[c][j] * nx[j] for j in range(len(x))) + biases[c]
            for c in range(num_classes)
        ]
        y_true.append(y)
        y_pred.append(max(range(num_classes), key=lambda c: logits[c]))
    return _score_predictions(y_true, y_pred, class_names)


def _tokenize_bow(text: str) -> list[str]:
    toks = re.findall(r"[a-z0-9]+", text.lower())
    bigrams = [f"{toks[i]}_{toks[i+1]}" for i in range(len(toks) - 1)]
    return toks + bigrams


def train_and_eval_tfidf_logreg_baseline(
    train_rows: list[dict],
    test_rows: list[dict],
    class_names: tuple[str, ...],
    max_vocab: int = 1200,
    epochs: int = 45,
    lr: float = 0.25,
    l2: float = 0.0005,
    seed: int = 42,
) -> dict:
    """Train a sparse unigram+bigram TF-IDF + L2 Logistic Regression baseline on train_rows only."""
    c2i = {c: i for i, c in enumerate(class_names)}
    num_classes = len(class_names)
    n_docs = len(train_rows)

    doc_tokens_list = [_tokenize_bow(r["text"]) for r in train_rows]
    df: Counter[str] = Counter()
    tf_total: Counter[str] = Counter()
    for toks in doc_tokens_list:
        tf_total.update(toks)
        for t in set(toks):
            df[t] += 1

    vocab_terms = [term for term, _ in tf_total.most_common(max_vocab) if df[term] >= 2]
    vocab = {term: idx for idx, term in enumerate(vocab_terms)}
    idf = [math.log((1.0 + n_docs) / (1.0 + df[term])) + 1.0 for term in vocab_terms]

    def _featurize(text: str) -> dict[int, float]:
        counts = Counter(_tokenize_bow(text))
        vec: dict[int, float] = {}
        norm_sq = 0.0
        for term, cnt in counts.items():
            vid = vocab.get(term)
            if vid is not None:
                val = (1.0 + math.log(cnt)) * idf[vid]
                vec[vid] = val
                norm_sq += val * val
        if norm_sq > 0:
            inv = 1.0 / math.sqrt(norm_sq)
            for k in vec:
                vec[k] *= inv
        return vec

    train_vecs = [(_featurize(r["text"]), c2i[r["label"]]) for r in train_rows]
    weights = [[0.0] * len(vocab_terms) for _ in range(num_classes)]
    biases = [0.0] * num_classes
    rng = random.Random(seed)

    for epoch in range(epochs):
        rng.shuffle(train_vecs)
        step_lr = lr / (1.0 + 0.05 * epoch)
        for vec, y in train_vecs:
            logits = [
                biases[c] + sum(weights[c][j] * v for j, v in vec.items())
                for c in range(num_classes)
            ]
            probs = _softmax(logits)
            for c in range(num_classes):
                err = probs[c] - (1.0 if c == y else 0.0)
                biases[c] -= step_lr * err
                for j, v in vec.items():
                    weights[c][j] -= step_lr * (err * v + l2 * weights[c][j])

    y_true = [c2i[r["label"]] for r in test_rows]
    y_pred = []
    for r in test_rows:
        vec = _featurize(r["text"])
        logits = [
            biases[c] + sum(weights[c][j] * v for j, v in vec.items())
            for c in range(num_classes)
        ]
        y_pred.append(max(range(num_classes), key=lambda c: logits[c]))

    res = _score_predictions(y_true, y_pred, class_names)
    res["vocab_size"] = len(vocab_terms)
    return res


def _majority_baseline(train_rows: list[dict], test_rows: list[dict], class_names: tuple[str, ...]) -> dict:
    c2i = {c: i for i, c in enumerate(class_names)}
    majority_cls = Counter(r["label"] for r in train_rows).most_common(1)[0][0]
    maj_id = c2i[majority_cls]
    y_true = [c2i[r["label"]] for r in test_rows]
    y_pred = [maj_id] * len(test_rows)
    res = _score_predictions(y_true, y_pred, class_names)
    res["predicted_class"] = majority_cls
    return res


def main() -> None:
    parser = argparse.ArgumentParser(description="Train PaperLens Rhetorical Classifier")
    parser.add_argument("--jsonl", type=Path, default=DEFAULT_DATASET_PATH, help="Labeled JSONL dataset")
    args = parser.parse_args()

    corpus = _load_jsonl_dataset(args.jsonl)
    if len(corpus) < 1000:
        raise ValueError(f"Expected >= 1,000 labeled sentences, got {len(corpus)}")

    train_rows, val_rows, test_rows = _group_stratified_split(corpus, seed=42)
    train_samples = _to_feature_samples(train_rows)
    val_samples = _to_feature_samples(val_rows)
    test_samples = _to_feature_samples(test_rows)

    # 5-fold group-stratified CV on train+val
    cv_pool = train_rows + val_rows
    folds = _kfold_split(cv_pool, k=5, seed=42)
    cv_accs: list[float] = []
    cv_f1s: list[float] = []
    for f_idx in range(5):
        f_val = folds[f_idx]
        f_train = [item for idx, fld in enumerate(folds) if idx != f_idx for item in fld]
        m = train_softmax_classifier(_to_feature_samples(f_train), len(ROLE_CLASSES))
        ev = evaluate_softmax(m, _to_feature_samples(f_val), ROLE_CLASSES)
        cv_accs.append(ev["accuracy"])
        cv_f1s.append(ev["macro_f1"])

    mean_acc = round(sum(cv_accs) / 5.0, 4)
    std_acc = round(math.sqrt(sum((a - mean_acc) ** 2 for a in cv_accs) / 5.0), 4)
    mean_f1 = round(sum(cv_f1s) / 5.0, 4)
    std_f1 = round(math.sqrt(sum((f - mean_f1) ** 2 for f in cv_f1s) / 5.0), 4)

    # Tune/train primary model on Train, measure on Val & Held-Out Test
    primary_model = train_softmax_classifier(train_samples, len(ROLE_CLASSES))
    val_metrics = evaluate_softmax(primary_model, val_samples, ROLE_CLASSES)
    test_metrics = evaluate_softmax(primary_model, test_samples, ROLE_CLASSES)

    # Re-evaluate final model trained on Train+Val against untouched Held-Out Test
    trainval_model = train_softmax_classifier(train_samples + val_samples, len(ROLE_CLASSES))
    trainval_test_metrics = evaluate_softmax(trainval_model, test_samples, ROLE_CLASSES)

    # Compare baselines on exact same Held-Out Test split (using Train+Val as fit pool cleanly)
    majority_metrics = _majority_baseline(cv_pool, test_rows, ROLE_CLASSES)
    tfidf_metrics = train_and_eval_tfidf_logreg_baseline(cv_pool, test_rows, ROLE_CLASSES)

    artifact = {
        "model_name": "paperlens-rhetorical-softmax-v2",
        "dataset": args.jsonl.name,
        "corpus_size": len(corpus),
        "classes": list(ROLE_CLASSES),
        "num_features": len(train_samples[0][0]),
        **trainval_model,
        "validation_metrics": val_metrics,
        "held_out_test_metrics": trainval_test_metrics,
    }
    weights_out = BACKEND_DIR / "app" / "services" / "trained_weights.json"
    weights_out.write_text(json.dumps(artifact, indent=2), encoding="utf-8")

    metrics_out = BACKEND_DIR / "eval" / "model_training_metrics.json"
    report = {
        "model_name": artifact["model_name"],
        "dataset": str(args.jsonl.relative_to(ROOT_DIR)).replace("\\", "/"),
        "corpus_size": len(corpus),
        "class_distribution": dict(Counter(r["label"] for r in corpus)),
        "splits": {
            "train": len(train_rows),
            "validation": len(val_rows),
            "held_out_test": len(test_rows),
        },
        "cross_validation_5fold": {
            "accuracy_mean": mean_acc,
            "accuracy_std": std_acc,
            "macro_f1_mean": mean_f1,
            "macro_f1_std": std_f1,
            "fold_accuracies": cv_accs,
            "fold_macro_f1s": cv_f1s,
        },
        "validation": val_metrics,
        "held_out_test_train_only": test_metrics,
        "held_out_test": trainval_test_metrics,
        "baselines_on_held_out_test": {
            "majority_class": majority_metrics,
            "tfidf_logistic_regression": tfidf_metrics,
        },
    }
    metrics_out.write_text(json.dumps(report, indent=2), encoding="utf-8")

    print("Training complete ->", weights_out)
    print(f"5-Fold CV Accuracy: {mean_acc:.4f} +/- {std_acc:.4f} | Macro-F1: {mean_f1:.4f} +/- {std_f1:.4f}")
    print(
        f"Held-Out Test (PaperLens 20-feat): Acc={trainval_test_metrics['accuracy']:.4f} "
        f"| Macro-F1={trainval_test_metrics['macro_f1']:.4f}"
    )
    print(
        f"Held-Out Test (TF-IDF+LogReg):     Acc={tfidf_metrics['accuracy']:.4f} "
        f"| Macro-F1={tfidf_metrics['macro_f1']:.4f}"
    )
    print(
        f"Held-Out Test (Majority):          Acc={majority_metrics['accuracy']:.4f} "
        f"| Macro-F1={majority_metrics['macro_f1']:.4f}"
    )


if __name__ == "__main__":
    main()
