use crate::types::AgoType;

/// Iterator over any iterable AgoType (lists, strings, ranges).
///
/// A concrete enum rather than `Box<dyn Iterator>`: no heap allocation per
/// loop and no virtual call per element, so the optimizer can see through
/// range loops.
pub enum AgoIter<'a> {
    Ints(std::slice::Iter<'a, i128>),
    Floats(std::slice::Iter<'a, f64>),
    Bools(std::slice::Iter<'a, bool>),
    Strings(std::slice::Iter<'a, String>),
    Any(std::slice::Iter<'a, AgoType>),
    Chars(std::str::Chars<'a>),
    /// `next` .. `end` inclusive; `done` once exhausted (handles i128::MAX).
    Range { next: i128, end: i128, done: bool },
    Empty,
}

impl<'a> Iterator for AgoIter<'a> {
    type Item = AgoType;

    #[inline]
    fn next(&mut self) -> Option<AgoType> {
        match self {
            AgoIter::Range { next, end, done } => {
                if *done || *next > *end {
                    return None;
                }
                let v = *next;
                if v == *end {
                    *done = true;
                } else {
                    *next = v + 1;
                }
                Some(AgoType::Int(v))
            }
            AgoIter::Ints(it) => it.next().map(|i| AgoType::Int(*i)),
            AgoIter::Floats(it) => it.next().map(|f| AgoType::Float(*f)),
            AgoIter::Bools(it) => it.next().map(|b| AgoType::Bool(*b)),
            AgoIter::Strings(it) => it.next().map(|s| AgoType::String(s.clone())),
            AgoIter::Any(it) => it.next().cloned(),
            AgoIter::Chars(it) => it.next().map(|c| AgoType::String(c.to_string())),
            AgoIter::Empty => None,
        }
    }

    fn size_hint(&self) -> (usize, Option<usize>) {
        match self {
            AgoIter::Ints(it) => it.size_hint(),
            AgoIter::Floats(it) => it.size_hint(),
            AgoIter::Bools(it) => it.size_hint(),
            AgoIter::Strings(it) => it.size_hint(),
            AgoIter::Any(it) => it.size_hint(),
            AgoIter::Chars(it) => it.size_hint(),
            AgoIter::Range { next, end, done } => {
                if *done || next > end {
                    (0, Some(0))
                } else {
                    let n = usize::try_from(end - next).ok().and_then(|n| n.checked_add(1));
                    (n.unwrap_or(usize::MAX), n)
                }
            }
            AgoIter::Empty => (0, Some(0)),
        }
    }
}

/// Creates an iterator for any iterable AgoType.
///
/// For types that are not iterable, it returns an empty iterator. The semantic
/// checker is expected to catch and report such errors before code generation.
#[inline]
pub fn into_iter(iterable: &AgoType) -> AgoIter<'_> {
    match iterable {
        AgoType::IntList(v) => AgoIter::Ints(v.iter()),
        AgoType::FloatList(v) => AgoIter::Floats(v.iter()),
        AgoType::BoolList(v) => AgoIter::Bools(v.iter()),
        AgoType::StringList(v) => AgoIter::Strings(v.iter()),
        AgoType::ListAny(v) => AgoIter::Any(v.iter()),
        AgoType::String(s) => AgoIter::Chars(s.chars()),
        AgoType::Range(r) => {
            if r.inclusive {
                AgoIter::Range { next: r.start, end: r.end, done: false }
            } else if r.end == i128::MIN {
                AgoIter::Empty
            } else {
                AgoIter::Range { next: r.start, end: r.end - 1, done: false }
            }
        }
        _ => AgoIter::Empty,
    }
}
