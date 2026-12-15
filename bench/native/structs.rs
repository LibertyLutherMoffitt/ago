use std::collections::HashMap;
fn main() {
    let mut p: HashMap<String, i64> = HashMap::from([("xa".into(), 0), ("ya".into(), 1)]);
    for i in 0..std::hint::black_box(1_000_000i64) {
        let v = p["xa"] + p["ya"];
        p.insert("xa".into(), v);
        p.insert("ya".into(), i % 3);
    }
    println!("{}", p["xa"]);
}
