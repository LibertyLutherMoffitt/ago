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
    # & not &&: and() evaluates both operands, so must the fast path
    assert "((*__f0) < (*__f1)) & (!((*__f0) > (0i128)))" in out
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


def test_native_int_pure_arithmetic():
    from src.AgoFastPath import native_int
    e = "add(&AgoType::Int(__n_sa), &modulo(&AgoType::Int(__n_ia), &AgoType::Int(7)))"
    assert native_int(e) == "(__n_sa + imod(__n_ia, (7i128)))"
    assert native_int("AgoType::Int(__n_x)") == "__n_x"
    assert native_int("multiply(&AgoType::Int(6), &AgoType::Int(7))") == "42i128"


def test_native_int_rejects_dynamic_values():
    from src.AgoFastPath import native_int
    assert native_int("add(&xa, &AgoType::Int(1))") is None  # AgoType variable
    assert native_int("fa(&AgoType::Int(1))") is None  # call may return inanis
    assert native_int("less_than(&AgoType::Int(__n_x), &AgoType::Int(1))") is None  # bool


def test_native_leaves_need_no_guard():
    assert fast_cond("less_equal(&AgoType::Int(__n_pa), &AgoType::Int(__n_na))") == "(__n_pa <= __n_na)"
    out = fast_value("add(&AgoType::Int(__n_pa), &ya)")
    assert out.startswith("(match (&ya, )")  # only the AgoType leaf is guarded


def test_float_trees_follow_runtime_promotion():
    from src.AgoFastPath import native_num
    e = "add(&AgoType::Int(__n_ia), &AgoType::Float(0.5))"
    assert native_num(e, "f") == "((__n_ia as f64) + (0.5f64))"
    assert native_num(e, "i") == "(((__n_ia as f64) + (0.5f64)) as i128)"
    # mixed Int/Float equality is false in the runtime: leave it to the runtime
    assert fast_cond("aequalam(&AgoType::Int(__n_ia), &AgoType::Float(__nf_xae))").startswith("matches!")
