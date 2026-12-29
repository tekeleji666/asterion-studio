"""Identify repeated JSON content for exploration without modifying stored output."""

from __future__ import annotations

from decimal import Decimal, DecimalException

from jsonpointer import JsonPointer

from .data_rules import exact_json
from .tasks import Issue, parse_json


def _shape(value, path, unordered):
    # A tag keeps booleans, numbers, nulls and strings distinct. Decimal preserves
    # small differences that would round to the same binary float.
    if isinstance(value, dict):
        return ("object", tuple((k, _shape(value[k], path + (k,), unordered)) for k in sorted(value)))
    if isinstance(value, list):
        items = [_shape(x, path + (str(i),), unordered) for i, x in enumerate(value)]
        if path in unordered:
            items.sort()
        return ("array", tuple(items))
    if type(value) is Decimal:
        return ("number", value)
    return (type(value).__name__, value)


def key(task, text):
    if task.format == "json":
        try:
            parse_json(text)
            paths = {tuple(JsonPointer(p).parts) for p in task.unordered_arrays}
            return _shape(exact_json(text), (), paths)
        except (Issue, DecimalException, RecursionError):
            pass
    return ("raw", text)


class CandidateIndex:
    """Ephemeral index. Hash matches still require exact structural equality."""

    def __init__(self, task):
        self.task = task
        self.raw = {}
        self.buckets = {}
        self.indexed = 0

    def annotate(self, item, history):
        # Rebuild lazily from the stored run on resume. Store only references
        # to existing strings and first-seen rounds, never parsed trees.
        while self.indexed < len(history):
            seen = history[self.indexed]
            text = seen["output"]
            self.raw.setdefault(text, seen)
            if self.task.format == "json" and group(seen) == seen["round"]:
                bucket = hash(key(self.task, text))
                self.buckets.setdefault(bucket, []).append(seen)
            self.indexed += 1
        raw = item["output"]
        identical = self.raw.get(raw)
        item["repeat_of"] = identical["round"] if identical else None
        if self.task.format != "json" or not history:
            return
        if identical:
            if group(identical) != identical["round"]:
                item["equivalent_to"] = group(identical)
            return
        current = key(self.task, raw)
        for old in self.buckets.get(hash(current), ()):
            if key(self.task, old["output"]) == current:
                item["equivalent_to"] = old["round"]
                return


def group(version):
    return version.get("equivalent_to") or version.get("repeat_of") or version["round"]
