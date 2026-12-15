use std::io::Write;
fn main() {
    let out = std::io::stdout();
    let mut w = std::io::BufWriter::new(out.lock());
    for i in 0..std::hint::black_box(200000) { let s = "line ".to_string() + &i.to_string() + ": " + "ago"; writeln!(w, "{}", s).unwrap(); }
}
