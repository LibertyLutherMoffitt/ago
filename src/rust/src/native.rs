//! Operations on native typed list locals.
//!
//! The code generator stores an int/float/bool list local as a plain
//! `Vec<i128>` / `Vec<f64>` / `Vec<bool>` when nothing needs it as an
//! AgoType. These mirror the runtime's typed-list rules exactly: an index is
//! `i as usize` (so a negative index is reported as a huge one), and
//! insertion is `Vec::insert`.

#[inline]
#[track_caller]
fn at<T: Copy>(v: &[T], i: i128) -> T {
    match usize::try_from(i).ok().and_then(|k| v.get(k)) {
        Some(x) => *x,
        None => panic!("Index out of bounds: {}", i as usize),
    }
}

/// `xaem[i]` (named so the fast path treats it as a native int).
#[inline]
#[track_caller]
pub fn __fni_at(v: &[i128], i: i128) -> i128 {
    at(v, i)
}

/// `xarum[i]`
#[inline]
#[track_caller]
pub fn __fnf_at(v: &[f64], i: i128) -> f64 {
    at(v, i)
}

/// `xas[i]`
#[inline]
#[track_caller]
pub fn __fnb_at(v: &[bool], i: i128) -> bool {
    at(v, i)
}

/// `xaem[i] = x`
#[inline]
#[track_caller]
pub fn list_put<T>(v: &mut [T], i: i128, x: T) {
    match usize::try_from(i).ok().and_then(|k| v.get_mut(k)) {
        Some(e) => *e = x,
        None => panic!("Index out of bounds: {}", i as usize),
    }
}

/// `xaem.inseri(i, x)`
#[inline]
#[track_caller]
pub fn list_insert<T>(v: &mut Vec<T>, i: i128, x: T) {
    v.insert(i as usize, x)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn index_rules_match_the_runtime() {
        let mut v = vec![1i128, 2, 3];
        assert_eq!(__fni_at(&v, 2), 3);
        list_put(&mut v, 0, 9);
        list_insert(&mut v, 3, 4);
        assert_eq!(v, vec![9, 2, 3, 4]);
        let r = std::panic::catch_unwind(|| __fni_at(&[1i128], -1));
        assert!(r.is_err());
    }
}
