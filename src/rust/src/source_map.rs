//! Runtime errors that point at the Ago source.
//!
//! Generated programs call `ago_source` first thing in `main`, passing the
//! user's file name, how many prelude lines precede it, and a table mapping
//! (line, column) in the generated main.rs to the Ago line. Programs are
//! built with line tables (no full debug info, no effect on optimisation),
//! so on a panic the hook can walk the backtrace, keep the frames that are in
//! main.rs, and translate them:
//!
//! ```text
//! error: List index 5 out of range for list of length 3
//!   --> sieve.ago:12
//!   called from sieve.ago:30
//! ```

use crate::functions::flush_stdout;
use std::sync::OnceLock;

struct Source {
    file: &'static str,
    prelude: u32,
    lines: &'static [(u32, u32, u32)], // (rust line, rust column, ago line)
}

static SOURCE: OnceLock<Source> = OnceLock::new();

/// Register the program's source map and install the panic hook.
pub fn ago_source(file: &'static str, prelude: u32, lines: &'static [(u32, u32, u32)]) {
    if SOURCE.set(Source { file, prelude, lines }).is_err() {
        return;
    }
    std::panic::set_hook(Box::new(|info| {
        flush_stdout();
        let msg = if let Some(s) = info.payload().downcast_ref::<&str>() {
            (*s).to_string()
        } else if let Some(s) = info.payload().downcast_ref::<String>() {
            s.clone()
        } else {
            "runtime error".to_string()
        };
        eprintln!("error: {}", msg);
        let mut frames = ago_frames();
        // Runtime functions are #[track_caller]: a panic in one reports the
        // generated code's call site, which survives inlining (the backtrace
        // frame of an inlined call may have no line).
        if let Some(place) = info.location().and_then(|l| ago_place(l.file(), l.line(), l.column())) {
            if frames.first() != Some(&place) {
                frames.insert(0, place);
            }
        }
        if frames.is_empty() {
            if let Some(loc) = info.location() {
                eprintln!("  (at {}:{})", loc.file(), loc.line());
            }
            return;
        }
        for (i, place) in frames.iter().enumerate() {
            let lead = if i == 0 { "  -->" } else { "  called from" };
            eprintln!("{} {}", lead, place);
        }
    }));
}

/// Ago locations of the backtrace's main.rs frames, innermost first.
fn ago_frames() -> Vec<String> {
    let Some(src) = SOURCE.get() else { return Vec::new() };
    let bt = std::backtrace::Backtrace::force_capture().to_string();
    if std::env::var_os("AGO_RAW_BACKTRACE").is_some() {
        eprintln!("{}", bt); // debugging the compiler: the Rust-level frames
    }
    let mut out: Vec<String> = Vec::new();
    for line in bt.lines() {
        let Some(at) = line.find("src/main.rs:") else { continue };
        let mut nums = line[at + "src/main.rs:".len()..]
            .split(|c: char| !c.is_ascii_digit())
            .filter(|s| !s.is_empty())
            .map(|s| s.parse::<u32>().unwrap_or(0));
        let Some(rl) = nums.next() else { continue };
        // column 0 (or none) means unknown: take the last statement on the line
        let col = match nums.next() {
            Some(0) | None => u32::MAX,
            Some(c) => c,
        };
        if let Some(place) = place_of(src, rl, col) {
            if out.last() != Some(&place) {
                out.push(place);
            }
        }
    }
    out
}

/// The Ago place of a panic location, when it is in the generated main.rs.
fn ago_place(file: &str, line: u32, col: u32) -> Option<String> {
    if !file.ends_with("src/main.rs") {
        return None;
    }
    place_of(SOURCE.get()?, line, col)
}

fn place_of(src: &Source, line: u32, col: u32) -> Option<String> {
    let ago = lookup(src.lines, line, col)?;
    Some(if ago > src.prelude {
        format!("{}:{}", src.file, ago - src.prelude)
    } else {
        format!("the prelude, line {}", ago)
    })
}

/// The Ago line of the last tagged statement at or before (line, col).
fn lookup(table: &[(u32, u32, u32)], line: u32, col: u32) -> Option<u32> {
    let i = table.partition_point(|&(l, c, _)| (l, c) <= (line, col));
    if i == 0 {
        None
    } else {
        Some(table[i - 1].2)
    }
}

#[cfg(test)]
mod tests {
    use super::lookup;

    #[test]
    fn picks_the_closest_tag_before() {
        let t = [(3, 5, 1), (4, 5, 2), (4, 40, 3), (9, 1, 7)];
        assert_eq!(lookup(&t, 4, 10), Some(2));
        assert_eq!(lookup(&t, 4, 41), Some(3));
        assert_eq!(lookup(&t, 6, 1), Some(3));
        assert_eq!(lookup(&t, 2, 1), None);
    }
}
