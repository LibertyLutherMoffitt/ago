fn main() {
    let n = std::hint::black_box(3000i64);
    let mut s = 0i64;
    for i in 0..n { for j in 0..n { s += (i * j) % 7; } }
    println!("{}", s);
}
