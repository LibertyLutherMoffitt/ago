"""Tests for the guarded Int fast-path rewrite (src/AgoFastPath.py)."""

from src.AgoFastPath import fast_cond, fast_value
from test.test_codegen import compile_and_run


def test_rewrites_int_tree():
    out = fast_value("add(&xa, &multiply(&ya, &AgoType::Int(3)))")
    assert out.startswith("(match (&xa, &ya, )")
    assert "AgoType::Int(((*__f0) + ((*__f1) * (3i128))))" in out
    assert out.endswith("_ => add(&xa, &multiply(&ya, &AgoType::Int(3))) })")


def test_constant_folding():
    assert fast_value("subtract(&AgoType::Int(10), &AgoType::Int(3))") == "AgoType::Int(7)"


def test_leaves_unknown_shapes_alone():
    for expr in [
        "xa",
        "AgoType::Int(1)",
        'add(&xes, &AgoType::String("a".to_string()))',
        "get(&luum, &ia)",
    ]:
        assert fast_value(expr) == expr


def test_opaque_calls_hoisted_in_order():
    out = fast_value("add(&fa(&xa), &ga(&ya))")
    assert out.index("let __t0 = fa(&xa);") < out.index("let __t1 = ga(&ya);")
    assert "_ => add(&__t0, &__t1)" in out


def test_no_hoisting_with_division():
    expr = "divide(&fa(&xa), &ga(&ya))"
    assert fast_value(expr) == expr


def test_condition():
    out = fast_cond("and(&less_than(&xa, &ya), &not(&greater_than(&xa, &AgoType::Int(0))))")
    assert "((*__f0) < (*__f1)) && (!((*__f0) > (0i128)))" in out
    assert fast_cond("flagam") == "matches!(flagam, AgoType::Bool(true))"


def test_runtime_semantics_preserved():
    src = """
xa := 7
yae := 2.5
zium := xa * 2 + 1
dici(zes)
wae := yae * 2 + xa
dici(wes)
qa := 0 - 9
ra := qa / 2
sa := qa % 4
dici(res)
dici(ses)
si xa > 3 et non (xa > 10) {
    dici("ok")
}
"""
    assert compile_and_run(src).split() == ["15", "12", "-4", "-1", "ok"]
