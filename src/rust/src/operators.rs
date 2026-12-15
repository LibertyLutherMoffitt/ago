use crate::types::{AgoRange, AgoType};

// --- Operator Functions ---

/// Type-error panic kept out of line so inlined operator fast paths stay
/// small (the formatting machinery is not duplicated into every caller).
#[cold]
#[inline(never)]
#[track_caller]
fn type_panic(what: &str, left: &AgoType, right: &AgoType) -> ! {
    panic!("{} {:?} and {:?}", what, left, right)
}

macro_rules! numeric_op {
    ($name:ident, $op:tt) => {
        #[inline]
        #[track_caller]
        pub fn $name(left: &AgoType, right: &AgoType) -> AgoType {
            match (left, right) {
                (AgoType::Float(a), AgoType::Float(b)) => AgoType::Float(a $op b),
                (AgoType::Float(a), AgoType::Int(b)) => AgoType::Float(a $op (*b as f64)),
                (AgoType::Int(a), AgoType::Float(b)) => AgoType::Float((*a as f64) $op b),
                (AgoType::Int(a), AgoType::Int(b)) => AgoType::Int(a $op b),
                _ => type_panic("Cannot perform numeric operation on", left, right),
            }
        }
    };
}

macro_rules! bitwise_op {
    ($name:ident, $op:tt) => {
        #[track_caller]
        pub fn $name(left: &AgoType, right: &AgoType) -> AgoType {
            match (left, right) {
                (AgoType::Int(a), AgoType::Int(b)) => AgoType::Int(a $op b),
                _ => panic!("Cannot perform bitwise operation on {:?} and {:?}", left, right),
            }
        }
    };
}

macro_rules! comparison_op {
    ($name:ident, $op:tt) => {
        #[inline]
        #[track_caller]
        pub fn $name(left: &AgoType, right: &AgoType) -> AgoType {
            let result = match (left, right) {
                (AgoType::Float(a), AgoType::Float(b)) => a $op b,
                (AgoType::Float(a), AgoType::Int(b)) => a $op &(*b as f64),
                (AgoType::Int(a), AgoType::Float(b)) => &(*a as f64) $op b,
                (AgoType::Int(a), AgoType::Int(b)) => a $op b,
                (AgoType::String(a), AgoType::String(b)) => a $op b,
                _ => type_panic("Cannot perform comparison on", left, right),
            };
            AgoType::Bool(result)
        }
    };
}

/// Implements the '..' operator for inclusive ranges.
#[inline]
#[track_caller]
pub fn slice(left: &AgoType, right: &AgoType) -> AgoType {
    match (left, right) {
        (AgoType::Int(start), AgoType::Int(end)) => AgoType::range(AgoRange {
            start: *start,
            end: *end,
            inclusive: true,
        }),
        _ => panic!(
            "Range operators can only be used with integers, but got {:?} and {:?}",
            left, right
        ),
    }
}

/// Implements the '.<' operator for exclusive ranges.
#[inline]
#[track_caller]
pub fn sliceto(left: &AgoType, right: &AgoType) -> AgoType {
    match (left, right) {
        (AgoType::Int(start), AgoType::Int(end)) => AgoType::range(AgoRange {
            start: *start,
            end: *end,
            inclusive: false,
        }),
        _ => panic!(
            "Range operators can only be used with integers, but got {:?} and {:?}",
            left, right
        ),
    }
}

/// Native bounds for `pro x in a..b` / `pro x in a.<b` loops over a range
/// literal. Same error as `slice`/`sliceto` for non-integers.
#[inline]
#[track_caller]
pub fn int_range(left: &AgoType, right: &AgoType, inclusive: bool) -> std::ops::RangeInclusive<i128> {
    match (left, right) {
        (AgoType::Int(start), AgoType::Int(end)) => {
            if inclusive {
                *start..=*end
            } else if *end == i128::MIN {
                1..=0
            } else {
                *start..=(*end - 1)
            }
        }
        _ => panic!(
            "Range operators can only be used with integers, but got {:?} and {:?}",
            left, right
        ),
    }
}

/// Implements the '+' operator.
/// Handles numeric addition, string concatenation, and list concatenation.
#[inline]
#[track_caller]
pub fn add(left: &AgoType, right: &AgoType) -> AgoType {
    if let (AgoType::Int(a), AgoType::Int(b)) = (left, right) {
        return AgoType::Int(a + b);
    }
    add_slow(left, right)
}

#[inline(never)]
#[track_caller]
fn add_slow(left: &AgoType, right: &AgoType) -> AgoType {
    match (left, right) {
        // Numeric
        (AgoType::Float(a), AgoType::Float(b)) => AgoType::Float(a + b),
        (AgoType::Float(a), AgoType::Int(b)) => AgoType::Float(a + (*b as f64)),
        (AgoType::Int(a), AgoType::Float(b)) => AgoType::Float((*a as f64) + b),
        (AgoType::Int(a), AgoType::Int(b)) => AgoType::Int(a + b),

        // String concat
        (AgoType::String(a), AgoType::String(b)) => {
            let mut s = String::with_capacity(a.len() + b.len());
            s.push_str(a);
            s.push_str(b);
            AgoType::String(s)
        }

        // List concat
        (AgoType::IntList(a), AgoType::IntList(b)) => {
            let mut new_list = a.clone();
            new_list.extend_from_slice(b);
            AgoType::IntList(new_list)
        }
        (AgoType::FloatList(a), AgoType::FloatList(b)) => {
            let mut new_list = a.clone();
            new_list.extend_from_slice(b);
            AgoType::FloatList(new_list)
        }
        (AgoType::BoolList(a), AgoType::BoolList(b)) => {
            let mut new_list = a.clone();
            new_list.extend_from_slice(b);
            AgoType::BoolList(new_list)
        }
        (AgoType::StringList(a), AgoType::StringList(b)) => {
            let mut new_list = a.clone();
            new_list.extend_from_slice(b);
            AgoType::StringList(new_list)
        }
        (AgoType::ListAny(a), AgoType::ListAny(b)) => {
            let mut new_list = a.clone();
            new_list.extend_from_slice(b);
            AgoType::ListAny(new_list)
        }

        _ => panic!("Cannot add {:?} and {:?}", left, right),
    }
}

numeric_op!(subtract, -);
numeric_op!(multiply, *);
/// i128 division is a library call (~10x slower than i64); most values fit
/// in i64, so divide there when that is exact.  i64::MIN / -1 overflows i64
/// but not i128, so it takes the slow path.
macro_rules! int_div_op {
    ($name:ident, $op:tt) => {
        #[inline]
        #[track_caller]
        pub fn $name(left: &AgoType, right: &AgoType) -> AgoType {
            match (left, right) {
                (AgoType::Int(a), AgoType::Int(b)) => {
                    if let (Ok(x), Ok(y)) = (i64::try_from(*a), i64::try_from(*b)) {
                        if y != 0 && !(x == i64::MIN && y == -1) {
                            return AgoType::Int((x $op y) as i128);
                        }
                    }
                    AgoType::Int(a $op b)
                }
                (AgoType::Float(a), AgoType::Float(b)) => AgoType::Float(a $op b),
                (AgoType::Float(a), AgoType::Int(b)) => AgoType::Float(a $op (*b as f64)),
                (AgoType::Int(a), AgoType::Float(b)) => AgoType::Float((*a as f64) $op b),
                _ => type_panic("Cannot perform numeric operation on", left, right),
            }
        }
    };
}

int_div_op!(divide, /);
int_div_op!(modulo, %);

/// Native `/` used by codegen fast paths; same result and panics as `divide`.
#[inline]
#[track_caller]
pub fn idiv(a: i128, b: i128) -> i128 {
    if let (Ok(x), Ok(y)) = (i64::try_from(a), i64::try_from(b)) {
        if y != 0 && !(x == i64::MIN && y == -1) {
            return (x / y) as i128;
        }
    }
    a / b
}

/// Native `%` used by codegen fast paths; same result and panics as `modulo`.
#[inline]
#[track_caller]
pub fn imod(a: i128, b: i128) -> i128 {
    if let (Ok(x), Ok(y)) = (i64::try_from(a), i64::try_from(b)) {
        if y != 0 && !(x == i64::MIN && y == -1) {
            return (x % y) as i128;
        }
    }
    a % b
}

/// `target = target + right`, in place.  Strings and lists are appended to
/// instead of rebuilt, so accumulating loops are linear, not quadratic.
#[inline]
#[track_caller]
pub fn add_assign(target: &mut AgoType, right: &AgoType) {
    match (&mut *target, right) {
        (AgoType::Int(a), AgoType::Int(b)) => *a += *b,
        (AgoType::Float(a), AgoType::Float(b)) => *a += *b,
        (AgoType::Float(a), AgoType::Int(b)) => *a += *b as f64,
        (AgoType::String(a), AgoType::String(b)) => a.push_str(b),
        (AgoType::IntList(a), AgoType::IntList(b)) => a.extend_from_slice(b),
        (AgoType::FloatList(a), AgoType::FloatList(b)) => a.extend_from_slice(b),
        (AgoType::BoolList(a), AgoType::BoolList(b)) => a.extend_from_slice(b),
        (AgoType::StringList(a), AgoType::StringList(b)) => a.extend_from_slice(b),
        (AgoType::ListAny(a), AgoType::ListAny(b)) => a.extend_from_slice(b),
        _ => *target = add(target, right),
    }
}

/// `add_assign` into a typed name: only the general (type-changing) arm
/// needs converting back to the name's type, so the fast arms stay as-is.
#[inline]
#[track_caller]
pub fn add_assign_as(target: &mut AgoType, right: &AgoType, t: crate::types::TargetType) {
    match (&mut *target, right) {
        (AgoType::Int(a), AgoType::Int(b)) => *a += *b,
        (AgoType::Float(a), AgoType::Float(b)) => *a += *b,
        (AgoType::Float(a), AgoType::Int(b)) => *a += *b as f64,
        (AgoType::String(a), AgoType::String(b)) => a.push_str(b),
        (AgoType::IntList(a), AgoType::IntList(b)) => a.extend_from_slice(b),
        (AgoType::FloatList(a), AgoType::FloatList(b)) => a.extend_from_slice(b),
        (AgoType::BoolList(a), AgoType::BoolList(b)) => a.extend_from_slice(b),
        (AgoType::StringList(a), AgoType::StringList(b)) => a.extend_from_slice(b),
        (AgoType::ListAny(a), AgoType::ListAny(b)) => a.extend_from_slice(b),
        _ => add_assign_as_slow(target, right, t),
    }
}

#[cold]
#[inline(never)]
#[track_caller]
fn add_assign_as_slow(target: &mut AgoType, right: &AgoType, t: crate::types::TargetType) {
    *target = crate::casting::conform(add(target, right), t);
}

comparison_op!(greater_than, >);
comparison_op!(greater_equal, >=);
comparison_op!(less_than, <);
comparison_op!(less_equal, <=);

bitwise_op!(bitwise_and, &);
bitwise_op!(bitwise_or, |);
bitwise_op!(bitwise_xor, ^);

/// Implements the logical 'and' operator. Panics if inputs are not booleans.
#[inline]
#[track_caller]
pub fn and(left: &AgoType, right: &AgoType) -> AgoType {
    match (left, right) {
        (AgoType::Bool(a), AgoType::Bool(b)) => AgoType::Bool(*a && *b),
        _ => panic!("Cannot perform logical 'and' on {:?} and {:?}", left, right),
    }
}

/// Implements the logical 'or' operator. Panics if inputs are not booleans.
#[inline]
#[track_caller]
pub fn or(left: &AgoType, right: &AgoType) -> AgoType {
    match (left, right) {
        (AgoType::Bool(a), AgoType::Bool(b)) => AgoType::Bool(*a || *b),
        _ => panic!("Cannot perform logical 'or' on {:?} and {:?}", left, right),
    }
}

/// Implements the unary 'not' operator.
#[inline]
#[track_caller]
pub fn not(val: &AgoType) -> AgoType {
    match val {
        AgoType::Bool(a) => AgoType::Bool(!a),
        _ => panic!("Cannot perform logical 'not' on {:?}", val),
    }
}

/// Implements the unary '-' operator.
#[inline]
#[track_caller]
pub fn unary_minus(val: &AgoType) -> AgoType {
    match val {
        AgoType::Int(a) => AgoType::Int(-a),
        AgoType::Float(a) => AgoType::Float(-a),
        _ => panic!("Cannot perform unary minus on {:?}", val),
    }
}

/// Implements the unary '+' operator (generally a no-op).
#[inline]
#[track_caller]
pub fn unary_plus(val: &AgoType) -> AgoType {
    match val {
        AgoType::Int(_) | AgoType::Float(_) => val.clone(),
        _ => panic!("Cannot perform unary plus on {:?}", val),
    }
}

/// Implements the 'in' operator.
#[track_caller]
pub fn contains(haystack: &AgoType, needle: &AgoType) -> AgoType {
    let result = match haystack {
        AgoType::String(h) => {
            if let AgoType::String(n) = needle {
                h.contains(n)
            } else {
                panic!("Can only search for a String in a String, not {:?}", needle);
            }
        }
        AgoType::Struct(h) => {
            if let AgoType::String(n) = needle {
                h.contains_key(n)
            } else {
                panic!(
                    "Struct keys must be Strings, cannot search for {:?}",
                    needle
                );
            }
        }
        AgoType::IntList(h) => h.contains(match needle {
            AgoType::Int(n) => n,
            _ => panic!("Can only search for an Int in an IntList, not {:?}", needle),
        }),
        AgoType::FloatList(h) => h.contains(match needle {
            AgoType::Float(n) => n,
            _ => panic!(
                "Can only search for a Float in a FloatList, not {:?}",
                needle
            ),
        }),
        AgoType::BoolList(h) => h.contains(match needle {
            AgoType::Bool(n) => n,
            _ => panic!("Can only search for a Bool in a BoolList, not {:?}", needle),
        }),
        AgoType::StringList(h) => h.contains(match needle {
            AgoType::String(n) => n,
            _ => panic!(
                "Can only search for a String in a StringList, not {:?}",
                needle
            ),
        }),
        AgoType::ListAny(h) => h.contains(needle), // relies on AgoType's PartialEq
        _ => panic!("The 'in' operator is not supported for {:?}", haystack),
    };
    AgoType::Bool(result)
}

/// Implements the null-coalescing '?:' operator.
/// Returns the left value if it is not Null. Otherwise, returns the right value.
/// Panics if both values are Null.
#[track_caller]
pub fn elvis(left: &AgoType, right: &AgoType) -> AgoType {
    if !matches!(left, AgoType::Null) {
        return left.clone();
    }
    if !matches!(right, AgoType::Null) {
        return right.clone();
    }
    panic!("Cannot coalesce two null values with '?:' operator");
}
