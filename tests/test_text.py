"""Tests for the human-text policy."""

from messradio.text import TextPolicy, is_human_text


def test_text_of_twenty_characters_or_fewer_is_dropped() -> None:
    policy = TextPolicy()
    assert not is_human_text("ST", policy)
    assert not is_human_text("gm", policy)
    assert not is_human_text("a" * 20, policy)
    assert is_human_text("a" * 21, policy)
    assert is_human_text("gm from b1ockk messradio", policy)
    assert is_human_text("gm from b1ockk\nmessradio", policy)


def test_inscriptions_and_json_protocols_fail() -> None:
    policy = TextPolicy()
    mint = 'data:,{"p":"edmt","op":"emt-mint","tick":"enat","blk":"26650807","fee":"2019906"}'
    batch = (
        'data:,{"p":"edmt","op":"emt-batch-transfer","tick":"enat","items":'
        '[{"amt":"1","to":"0x0000000000000000000000000000000000000000","src":"26650807"}]}'
    )
    assert not is_human_text(mint, policy)
    assert not is_human_text(batch, policy)
    assert not is_human_text('{"p":"edmt","op":"emt-mint"}', policy)
    assert is_human_text("gm from b1ockk messradio", policy)
    assert is_human_text("see the data today on this chain", policy)


def test_numbers_controls_and_bidi_fail() -> None:
    policy = TextPolicy()
    assert not is_human_text("12345", policy)
    assert not is_human_text("   \n", policy)
    assert not is_human_text("hello\x00world", policy)
    assert not is_human_text("hello\x01", policy)
    assert not is_human_text("hello\u202e", policy)
    assert not is_human_text("", policy)


def test_min_chars_uses_stripped_length() -> None:
    policy = TextPolicy(min_chars=2)
    assert is_human_text("  ab  ", policy)
    assert not is_human_text("  a  ", policy)


def test_printable_ratio_boundary() -> None:
    policy = TextPolicy(printable_ratio=0.98)
    assert is_human_text("a" * 98 + "\ue000" * 2, policy)
    assert not is_human_text("a" * 97 + "\ue000" * 3, policy)


def test_max_chars_is_inclusive() -> None:
    policy = TextPolicy(min_chars=1, max_chars=10)
    assert is_human_text("a" * 10, policy)
    assert not is_human_text("a" * 11, policy)


def test_policy_rejects_bad_limits() -> None:
    try:
        TextPolicy(min_chars=0)
    except ValueError as exc:
        assert "min_chars" in str(exc)
    else:
        raise AssertionError("expected ValueError")
