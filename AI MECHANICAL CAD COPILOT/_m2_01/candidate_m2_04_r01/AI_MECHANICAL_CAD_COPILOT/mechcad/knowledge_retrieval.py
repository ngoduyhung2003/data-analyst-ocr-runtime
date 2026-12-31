#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""AI CAD Copilot M2-03A: Vietnamese technical knowledge card retrieval.

General phrase, term, and Vietnamese spelling-variant retrieval over kien_thuc/the_tri_thuc.json.
Never hardcodes card IDs for specific questions; preserves card source and scope metadata.
"""
from __future__ import annotations

import re
import unicodedata

_TOKEN_RE = re.compile(r"[a-zA-ZÀ-ỹ0-9]+(?:[.,:/-][a-zA-ZÀ-ỹ0-9]+)*")

_STOPWORDS = frozenset({
    "cua", "cac", "va", "la", "co", "khong", "cho", "tu", "tren", "trong",
    "voi", "duoc", "theo", "mot", "nhung", "khi", "nay", "hay", "de", "ve",
    "nhu", "phai", "can", "chi", "du", "lieu", "ban", "ve", "danh", "gia",
    "ngan", "gon", "ket", "luan", "thong", "tin", "doi", "tuong", "quan", "he",
    "deu", "dung", "don", "vi", "layout", "model", "dxf",
})

# General Vietnamese orthography variants (i/y)
_ORTHO_MAP = {
    "ti": "ty",
    "ki": "ky",
    "li": "ly",
    "qui": "quy",
}

# General mechanical CAD bilingual/synonym term expansions (no card IDs)
_TERM_EXPANSIONS = {
    "ty le": ("ty so", "ti so"),
    "ty so": ("ty le", "ti le"),
    "lineweight": ("chieu rong net", "net dam", "net manh"),
    "linetype": ("kieu net", "net dut", "net lien"),
    "tolerance": ("dung sai", "gioi han kich thuoc"),
    "fit": ("kieu lap", "lap long", "lap chat"),
    "clamp": ("luc kep", "kep chat"),
}


def strip_accents(text: str) -> str:
    text = text.replace("đ", "d").replace("Đ", "D")
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def normalize_tokens(text: str) -> list[str]:
    raw = strip_accents(text.lower())
    toks = []
    for tok in _TOKEN_RE.findall(raw):
        norm = _ORTHO_MAP.get(tok, tok)
        if len(norm) >= 2 and norm not in _STOPWORDS:
            toks.append(norm)
    return toks


def extract_ngrams(tokens: list[str], n: int = 2) -> set[str]:
    if len(tokens) < n:
        return set()
    return {" ".join(tokens[i:i + n]) for i in range(len(tokens) - n + 1)}


def _expand_query(tokens: list[str]) -> tuple[set[str], set[str]]:
    unigrams = set(tokens)
    bigrams = extract_ngrams(tokens, 2)
    extra_u = set()
    extra_b = set()
    for term in list(unigrams) + list(bigrams):
        for exp in _TERM_EXPANSIONS.get(term, ()):
            exp_toks = normalize_tokens(exp)
            extra_u.update(exp_toks)
            extra_b.update(extract_ngrams(exp_toks, 2))
    return unigrams | extra_u, bigrams | extra_b


def score_card(question: str, card: dict) -> float:
    q_tokens = normalize_tokens(question)
    if not q_tokens:
        return 0.0
    q_uni, q_bi = _expand_query(q_tokens)

    field_weights = (
        ("title", 3.0),
        ("keywords", 2.5),
        ("rule", 1.5),
        ("scope", 0.8),
    )
    score = 0.0
    matched_uni = set()
    matched_bi = set()
    for field, weight in field_weights:
        ftoks = normalize_tokens(str(card.get(field, "")))
        f_uni = set(ftoks)
        f_bi = extract_ngrams(ftoks, 2)
        u_hits = (q_uni & f_uni) - matched_uni
        b_hits = (q_bi & f_bi) - matched_bi
        score += len(u_hits) * weight
        score += len(b_hits) * (weight * 2.5)
        matched_uni.update(u_hits)
        matched_bi.update(b_hits)
    return round(score, 4)


def retrieve_cards(question: str, cards: list[dict], limit: int = 3, min_score: float = 2.0) -> list[dict]:
    scored = []
    for idx, card in enumerate(cards):
        sc = score_card(question, card)
        if sc >= min_score:
            scored.append((sc, -idx, card))
    scored.sort(key=lambda x: (-x[0], -x[1]))
    return [c for _, _, c in scored[:limit]]
