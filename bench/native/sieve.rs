fn main() {
    let n = std::hint::black_box(2_000_000usize);
    let mut flags = vec![true; n + 1];
    let mut count = 0;
    let mut p = 2;
    while p <= n {
        if flags[p] { count += 1; let mut m = p * p; while m <= n { flags[m] = false; m += p; } }
        p += 1;
    }
    println!("{}", count);
}
