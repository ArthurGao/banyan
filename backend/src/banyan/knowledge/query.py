"""A question as FTS5 trigram terms. The trigram tokenizer matches substrings of three characters
or more, so a whole sentence would match nothing: ASCII words and every 3-character window of CJK
text become terms joined with OR (BM25 then ranks by how many hit). Two-character CJK words are
below the tokenizer's reach and go to a LIKE fallback."""

import re

MAX_TERMS = 64
_WORD = re.compile(r"[a-z0-9_]+")
# Kana, CJK ideographs and Hangul: scripts written without spaces between words.
_CJK = re.compile("[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]+")


def match_terms(question: str) -> list[str]:
    text = question.lower()
    terms: list[str] = []
    for found in sorted([*_WORD.finditer(text), *_CJK.finditer(text)], key=lambda m: m.start()):
        piece = found.group()
        if _WORD.fullmatch(piece):
            terms += [piece] if len(piece) >= 3 else []
        else:
            terms += [piece[i : i + 3] for i in range(len(piece) - 2)]
    return list(dict.fromkeys(terms))[:MAX_TERMS]


def like_terms(question: str) -> list[str]:
    """Two-character words (`AI`, `握手`): too short for the trigram tokenizer."""
    text = question.lower()
    found = [m for m in [*_WORD.finditer(text), *_CJK.finditer(text)] if len(m.group()) == 2]
    return list(dict.fromkeys(m.group() for m in sorted(found, key=lambda m: m.start())))


def excerpt(body: str, terms: list[str], max_chars: int) -> str:
    """At most `max_chars` of `body`, around the first place a term appears (a long note would
    not fit the answer's context budget whole; steward returns chunks for the same reason)."""
    if len(body) <= max_chars:
        return body
    lowered = body.lower()
    hits = [i for i in (lowered.find(t) for t in terms) if i >= 0]
    start = max(0, min(hits) - max_chars // 4) if hits else 0
    return body[start : start + max_chars]


def fts_expression(terms: list[str]) -> str | None:
    if not terms:
        return None
    return " OR ".join('"' + term.replace('"', '""') + '"' for term in terms)
