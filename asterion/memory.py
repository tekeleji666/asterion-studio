"""Local bilingual BM25 retrieval. A match is never added to prompts automatically."""

import math
import re
from collections import Counter

from .frontmatter import parse_frontmatter
from .tasks import Issue, Note, text_of

_TOKEN_RE = re.compile(r"[a-zA-Z0-9]+|[\u4e00-\u9fff]{1,2}")
_STOP_TOKENS = {
    "请帮",
    "帮我",
    "我做",
    "做一",
    "一次",
    "一下",
    "这个",
    "那个",
    "一个",
    "用户",
    "问题",
    "回答",
    "生成",
    "使用",
    "需要",
}


def _token_list(text: str) -> list[str]:
    raw = str(text or "").lower().replace("_", " ").replace("-", " ")
    tokens = [m.group(0) for m in _TOKEN_RE.finditer(raw)]
    for chunk in re.findall(r"[\u4e00-\u9fff]+", raw):
        if len(chunk) >= 2:
            tokens.extend(chunk[i : i + 2] for i in range(len(chunk) - 1))
    expanded: list[str] = []
    for token in tokens:
        if not token.strip() or token in _STOP_TOKENS:
            continue
        expanded.append(token)
        if len(token) > 3 and token.endswith("s"):
            expanded.append(token[:-1])
    return expanded


def retrieve(query: str, catalog: list[dict], limit=5, min_score=0.0) -> list[dict]:
    query_terms = _token_list(query)
    query_tokens = set(query_terms)
    if not query_tokens:
        return []

    docs: list[tuple[dict, list[str]]] = []
    document_frequency: Counter[str] = Counter()
    for skill in catalog:
        meta_terms = _token_list(skill["title"])
        body_terms = _token_list(skill["text"][:12000])
        terms = (meta_terms * 3) + body_terms
        if not terms:
            continue
        docs.append((skill, terms))
        document_frequency.update(set(terms))
    if not docs:
        return []

    avg_doc_len = sum(len(terms) for _, terms in docs) / max(1, len(docs))
    doc_count = len(docs)
    k1 = 1.4
    b = 0.75
    hits: list[dict] = []
    for skill, terms in docs:
        term_counts = Counter(terms)
        overlap = query_tokens & set(term_counts)
        if not overlap:
            continue
        raw_score = 0.0
        doc_len = max(1, len(terms))
        for token in sorted(overlap):
            tf = term_counts[token]
            idf = math.log(
                1 + (doc_count - document_frequency[token] + 0.5) / (document_frequency[token] + 0.5)
            )
            denom = tf + k1 * (1 - b + b * doc_len / max(1.0, avg_doc_len))
            raw_score += idf * (tf * (k1 + 1)) / max(denom, 0.0001)
        name_bonus = 0.15 if skill["title"].lower() in str(query or "").lower() else 0.0
        score = min(1.0, (raw_score / max(3.0, len(query_tokens))) + name_bonus)
        if score < float(min_score):
            continue
        hits.append(
            {
                "id": skill["id"],
                "score": round(score, 5),
                "terms": sorted(overlap, key=lambda token: (-len(token), token))[:4],
            }
        )
    hits.sort(key=lambda item: item["score"], reverse=True)
    return hits[:limit]


def import_skill(filename: str, raw: bytes) -> Note:
    if not filename.lower().endswith((".md", ".txt")):
        raise Issue("经验请使用 Markdown 或 TXT 文本。")
    doc = parse_frontmatter(text_of(raw).replace("\r\n", "\n"))
    title = doc.meta.get("name", "").strip() or filename.rsplit(".", 1)[0]
    body = doc.body.strip()
    if not doc.meta.get("name") and body.startswith("# "):
        first, _, more = body.partition("\n")
        if more.strip():
            title, body = first[2:].strip(), more.strip()
    description = doc.meta.get("description", "")
    if description and description not in body:
        body = description + "\n\n" + body
    if not title or len(title) > 120 or not body or len(body) > 12000:
        raise Issue("请使用 1–120 字的名称和 1–12,000 字的内容。")
    return Note(title=title, text=body)
