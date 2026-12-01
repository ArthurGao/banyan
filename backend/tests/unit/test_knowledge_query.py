"""How a question becomes FTS5 trigram terms (design §14): a sentence never matches as one phrase,
so it is cut into words and 3-character windows of CJK text, joined with OR."""

from banyan.knowledge import query


def test_a_chinese_question_becomes_trigrams() -> None:
    assert query.match_terms("TCP 三次握手为何不是两次？") == [
        "tcp", "三次握", "次握手", "握手为", "手为何", "为何不", "何不是", "不是两", "是两次",
    ]  # fmt: skip


def test_short_ascii_words_and_single_characters_are_dropped() -> None:
    assert query.match_terms("is it a k8s DNS 名") == ["k8s", "dns"]


def test_terms_are_unique_and_capped() -> None:
    assert query.match_terms("pods pods PODS") == ["pods"]
    many = " ".join(f"word{i:03d}" for i in range(100))
    assert len(query.match_terms(many)) == query.MAX_TERMS == 64


def test_two_char_words_fall_back_to_like() -> None:
    assert query.like_terms("握手 是什么 a") == ["握手"]


def test_the_expression_quotes_each_term() -> None:
    assert query.fts_expression(["tcp", "三次握"]) == '"tcp" OR "三次握"'
    assert query.fts_expression(['say"hi']) == '"say""hi"'
    assert query.fts_expression([]) is None
