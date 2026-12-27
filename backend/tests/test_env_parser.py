import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.services.env_parser import decode, encode, interpolate, parse, set_value


@pytest.mark.parametrize(("line", "value", "edited"), [
    ("K='v1'", "v1", "K='NEW'"),
    ("K= 'v1'", "v1", "K= 'NEW'"),
    ("K = 'v1'", "v1", "K = 'NEW'"),
    ("K= v1", "v1", "K= NEW"),
    ("K = v1", "v1", "K = NEW"),
    ('K="v1"', "v1", 'K="NEW"'),
    ("K=v1", "v1", "K=NEW"),
    ("  K=v1  ", "v1", "  K=NEW  "),
    ("export K=v1", "v1", "export K=NEW"),
    ("export  K = 'v1'", "v1", "export  K = 'NEW'"),
    ("K: v1", "v1", "K: NEW"),
    ("K=v1 # note", "v1", "K=NEW # note"),
    ("K=v1   # a # b", "v1", "K=NEW   # a # b"),
    ("K='v1' # note", "v1", "K='NEW' # note"),
    ("K='v1'# note", "v1", "K='NEW'# note"),
    ("K=   # c", "", "K=NEW   # c"),
    ("K= #c", "", "K=NEW #c"),
    ("K=", "", "K=NEW"),
    ("K=   ", "", "K=NEW   "),
    ("K=''", "", "K='NEW'"),
    ('K="" # c', "", 'K="NEW" # c'),
    ("K=v1#x", "v1#x", "K=NEW"),
    ("K=#x", "#x", "K=NEW"),
    ("K='a # b'", "a # b", "K='NEW'"),
    ("K='it\\'s' # y", "it's", "K='NEW' # y"),
    ('K="a\\"b"', 'a"b', 'K="NEW"'),
    ("K=a=b", "a=b", "K=NEW"),
    ("K=v1\t# not a comment for compose", "v1\t# not a comment for compose", "K=NEW"),
    ("K=\t v1", "v1", "K=\t NEW"),
    ("K=v1\r", "v1", "K=NEW\r"),
    ("K='v1'\r", "v1", "K='NEW'\r"),
    ("K='two\nlines'", "two\nlines", "K='NEW'"),
])
def test_formats(line, value, edited):
    for before, after in (("", ""), ("A=1\n# K=no\n", "\nZ='x' # y\n"), ("\ufeff", "\n")):
        text = before + line + after
        assert parse(text).values()["K"] == value
        assert set_value(text, "K", "NEW") == before + edited + after
        assert parse(edited).values()["K"] == "NEW"


def test_quoted_value_over_several_lines_hides_what_looks_like_a_variable():
    text = "KEY='-----BEGIN\nTAG=inside\n-----END'\nTAG=real\n"
    file = parse(text)
    assert [(e.key, e.line) for e in file.entries] == [("KEY", 1), ("TAG", 4)]
    assert set_value(text, "TAG", "x") == text.replace("real", "x")


def test_last_duplicate_wins_and_is_the_one_edited():
    text = "K=1\r\nX=2\r\nK='3'\r\n"
    assert parse(text).values()["K"] == "3"
    assert set_value(text, "K", "9") == "K=1\r\nX=2\r\nK='9'\r\n"


@pytest.mark.parametrize(("text", "expected"), [
    ("", "K=v\n"), ("A=1", "A=1\nK=v\n"), ("A=1\n", "A=1\nK=v\n"), ("A=1\r\nB=2", "A=1\r\nB=2\r\nK=v\r\n"),
    ("\ufeffA=1\n", "\ufeffA=1\nK=v\n"), ("#K=old\nK\n", "#K=old\nK\nK=v\n"),
])
def test_missing_variable_is_added_at_the_end(text, expected):
    assert set_value(text, "K", "v") == expected


@pytest.mark.parametrize("text", ["K='open", 'A=1\nK="open\nB=2\n'])
def test_unclosed_quote_is_not_editable(text):
    file = parse(text)
    assert file.bad_lines
    assert not file.get("K").editable
    with pytest.raises(ValueError, match="never closed"):
        set_value(text, "K", "v")


def test_bad_lines_are_reported_and_the_rest_still_read():
    file = parse("A=1\nJUNK LINE\nmy-secret text=3\n'q'=1\nB=2\nBARE\n")
    assert file.bad_lines == [2, 3, 4]
    assert file.values() == {"A": "1", "B": "2"}


@pytest.mark.parametrize("raw", ["a\nb", "a'b", 'a"b', " a", "a ", "a #b", "#a", "a\\"])
def test_values_that_need_quoting_are_refused(raw):
    with pytest.raises(ValueError, match="without changing the quotes"):
        set_value("K=v", "K", raw)


@pytest.mark.parametrize(("template", "expected"), [
    ("r/a:${T}", "r/a:1"), ("r/a:$T", "r/a:1"), ("${X:-d}", "d"), ("${E:-d}", "d"), ("${E-d}", ""), ("${T:-d}", "1"),
    ("${X:-${T}}", "1"), ("${X:-${Y:-z}}", "z"), ("${T:+y}", "y"), ("${X:+y}", ""), ("${T:?needed}", "1"),
    ("$$T", "$T"), ("$", "$"), ("${", "${"), ("${X}", ""), ("a${T}b${T}", "a1b1"),
])
def test_interpolate(template, expected):
    assert interpolate(template, {"T": "1", "E": ""}.get) == expected


def test_values_refer_to_earlier_ones_except_in_single_quotes():
    assert parse("A=1\nB=${A}2\nC='${A}'\nD=\"x$A\"\n").values() == {"A": "1", "B": "12", "C": "${A}", "D": "x1"}


pieces = st.sampled_from(["K", "=", "=", "'", '"', " ", "\t", "#", " #", "\n", "\r\n", "\\", "export ", "A", "v1.2",
                          "${A}", "$", ":", "é", "\ufeff", "K=", "K='v'", "\nB = ", "-"])
texts = st.lists(pieces, max_size=25).map("".join) | st.text(max_size=60)
tags = st.from_regex(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,20}", fullmatch=True)


@given(st.binary(max_size=80))
def test_any_bytes_survive(data):
    assert encode(parse(decode(data)).text) == data


@given(texts)
def test_spans_are_exact_and_ordered(text):
    position = 0
    for entry in parse(text).entries:
        assert position <= entry.start <= entry.end <= len(text)
        assert text[entry.start : entry.end] == entry.raw
        assert entry.line == text.count("\n", 0, entry.start) + 1
        position = entry.end


@given(texts, tags)
def test_an_edit_changes_one_value_and_nothing_else(text, tag):
    before = parse(text)
    entry = before.get("K")
    if entry and not entry.editable:
        return
    edited = set_value(text, "K", tag)
    after = parse(edited)
    if entry:
        assert edited == text[: entry.start] + tag + text[entry.end :]
        assert [(e.key, e.raw) for e in after.entries if e.start != after.get("K").start] == [
            (e.key, e.raw) for e in before.entries if e is not entry]
    else:
        assert edited.startswith(text)
    if not before.bad_lines or entry:
        assert after.values()["K"] == tag
