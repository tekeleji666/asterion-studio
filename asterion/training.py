"""The host owns the split and the score. Only unlabeled validation rows enter the runtime."""

from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import random
from dataclasses import dataclass
from pathlib import Path

from .tasks import Issue, parse_json


def compact(d):
    return json.dumps(d, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def finite(x):
    return type(x) in (int, float) and -1e50 <= x <= 1e50


def auc(labels, predictions):
    pairs = sorted(zip(predictions, labels))
    i = 0
    wins = 0
    neg = 0
    while i < len(pairs):
        j = i
        ones = 0
        while j < len(pairs) and pairs[j][0] == pairs[i][0]:
            ones += pairs[j][1]
            j += 1
        zeros = j - i - ones
        wins += ones * (neg + 0.5 * zeros)
        neg += zeros
        i = j
    return wins / (neg * (len(labels) - neg))


@dataclass
class Training:
    public: dict
    inputs: dict
    labels: list
    runtime: dict
    rows: list

    def validate(self, stage, raw):
        error = "阶段输出需要符合约定的 JSON。"
        train = self.public["training_rows"]
        valid = len(self.labels)
        try:
            obj = parse_json(raw)
            if stage == "features":
                error = "需要 train 与 test 两个等宽的有限数值矩阵，行数应与划分一致，列数 1–128。"
                if not isinstance(obj, dict) or set(obj) != {"train", "test"}:
                    raise ValueError()
                width = len(obj["train"][0])
                if not 1 <= width <= 128:
                    raise ValueError()
                for key, num in (("train", train), ("test", valid)):
                    if (
                        not isinstance(obj[key], list)
                        or len(obj[key]) != num
                        or any(
                            not isinstance(row, list)
                            or len(row) != width
                            or not all(finite(v) for v in row)
                            for row in obj[key]
                        )
                    ):
                        raise ValueError()
                return {"features.json": compact(obj)}, {"columns": width}
            error = "train 阶段输出需包含 models 数组，其中有 1–12 组预测。"
            if stage == "train" and (
                not isinstance(obj, dict)
                or set(obj) != {"models"}
                or not isinstance(obj["models"], list)
                or not 1 <= len(obj["models"]) <= 12
            ):
                raise ValueError()
            error = f"每组预测需要 {valid} 个有限数值。二分类返回 0–1 的正类概率。"
            binary = self.public["metric"] in ("auc", "accuracy")
            for predictions in obj["models"] if stage == "train" else [obj]:
                if (
                    not isinstance(predictions, list)
                    or len(predictions) != valid
                    or not all(finite(p) and (not binary or 0 <= p <= 1) for p in predictions)
                ):
                    raise ValueError()
            if stage == "train":
                return {"models.json": compact(obj)}, {"models": len(obj["models"])}
            return {"predictions.json": compact(obj)}, {"predictions": valid}
        except (ValueError, TypeError, IndexError, OverflowError, KeyError, RecursionError):
            raise Issue(error) from None

    def score(self, raw):
        self.validate("ensemble", raw)
        preds = parse_json(raw)
        y = self.labels
        metric = self.public["metric"]
        if metric == "auc":
            score = auc(y, preds)
        elif metric == "accuracy":
            score = sum((p >= 0.5) == t for p, t in zip(preds, y)) / len(y)
        elif metric == "mae":
            score = sum(abs(p - t) for p, t in zip(preds, y)) / len(y)
        else:
            score = math.sqrt(sum((p - t) ** 2 for p, t in zip(preds, y)) / len(y))
        return {
            **self.public,
            "score": score,
            "validation_row_numbers": self.rows,
            "predictions": preds,
        }


def split(task):
    ex = task.execution
    table = next((m for m in task.files if m.name == ex.dataset), None)
    if not table:
        raise Issue("请添加与训练表格名称一致的材料。")
    try:
        reader = csv.reader(
            io.StringIO(table.text.lstrip("\ufeff"), newline=""),
            delimiter="\t" if table.name.lower().endswith(".tsv") else ",",
            strict=True,
        )
        head = next(reader)
        if (
            not 2 <= len(head) <= 65
            or any(not k.strip() or len(k) > 120 for k in head)
            or len(set(head)) != len(head)
        ):
            raise Issue("训练表需要唯一且非空的表头，含目标列和 1–64 个特征列。")
        if ex.target not in head:
            raise Issue("训练表中找不到目标列。")
        rows = [r for r in reader if r]
    except (csv.Error, StopIteration):
        raise Issue("无法解析训练表格。") from None
    if not 10 <= len(rows) <= 5000 or any(len(row) != len(head) for row in rows):
        raise Issue("训练表需有 10–5,000 条等宽记录。")
    data = []
    target = []
    for row in rows:
        record = dict(zip(head, row))
        name = record.pop(ex.target).strip()
        if not name:
            raise Issue("目标列不能包含空白。")
        data.append(record)
        target.append(name)
    binary = ex.metric in ("accuracy", "auc")
    classes = None
    if binary:
        classes = sorted(set(target))
        if (
            len(classes) != 2
            or any(target.count(c) < 2 for c in classes)
            or any(len(c) > 100 for c in classes)
        ):
            raise Issue("分类需要两个类别，每类至少 2 条样本。使用按文本排序的第二类作为正类。")
        labels = [int(k == classes[1]) for k in target]
    else:
        try:
            labels = [float(k) for k in target]
        except ValueError:
            raise Issue("回归目标必须是数值。") from None
        if not all(finite(v) for v in labels):
            raise Issue("回归目标数值超出有效范围。")
    groups = (
        [[i for i, y in enumerate(labels) if y == c] for c in (0, 1)]
        if binary
        else [list(range(len(rows)))]
    )
    rng = random.Random(1701)
    train, valid = [], []
    for group in groups:
        rng.shuffle(group)
        n = max(1, round(len(group) * 0.2))
        valid.extend(group[:n])
        train.extend(group[n:])
    rng.shuffle(train)
    rng.shuffle(valid)
    holdout = [labels[i] for i in valid]
    payload = compact(
        {
            "train": [data[i] for i in train],
            "labels": [labels[i] for i in train],
            "test": [data[i] for i in valid],
        }
    )
    if len(payload.encode()) > 1_450_000:
        raise Issue("训练数据展开过大，请缩短列名或减少记录。")
    summary = {
        "target": ex.target,
        "metric": ex.metric,
        "columns": [k for k in head if k != ex.target],
        "training_rows": len(train),
        "validation_rows": len(valid),
        "seed": 1701,
        "split_id": hashlib.sha256(compact([train, valid]).encode()).hexdigest()[:12],
    }
    if binary:
        summary["classes"] = classes
    return Training(
        summary,
        {"data.json": payload},
        holdout,
        {"studio_ml.py": Path(__file__).with_name("studio_ml.py").read_text(encoding="utf8")},
        [i + 2 for i in valid],
    )


def contract(stage, training):
    common = (
        "可用 Python 标准库和 import studio_ml as ml。ml.data() 返回训练行字典列表、数字标签列表和"
        "不含标签的验证行字典列表。分类标签为 0/1，预测正类概率。仅在训练集拟合预处理。"
        "只向标准输出打印一次约定的 JSON，不输出解释。"
    )
    binary = training.public["metric"] in ("auc", "accuracy")
    return (
        common
        + {
            "features": "构造特征，输出 train、test 两个键，值为等宽二维数值列表。"
            "可用 ml.encode(train,test,columns=None,category_limit=8) 返回该字典。可提前加工特征。",
            "train": 'x,y,test = ml.features() 读取上一步矩阵和标签，输出 {"models":[一组预测列表,...]}。'
            f"可用 ml.linear(x,y,test,binary={binary},epochs=80,rate=0.2,l2=0.001)、"
            "ml.neighbors(x,y,test,k=5)、ml.forest(x,y,test,trees=24,depth=6,leaf=2,seed=17)"
            " 或自定义纯 Python 算法，各自返回预测列表。每组按原序预测所有验证行。",
            "ensemble": "合并 models.json 内的 models，输出单个数字列表。可用 ml.combine(weights=None) 求均值，"
            "传入与模型个数相等的权重列表可加权。指标由外部程序计算。",
        }[stage]
    )
