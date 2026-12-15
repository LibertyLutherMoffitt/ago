fn qs(xs: Vec<i64>) -> Vec<i64> {
    if xs.len() <= 1 { return xs; }
    let p = xs[0];
    let lo: Vec<i64> = xs[1..].iter().copied().filter(|&x| x < p).collect();
    let hi: Vec<i64> = xs[1..].iter().copied().filter(|&x| x >= p).collect();
    let mut r = qs(lo); r.push(p); r.extend(qs(hi)); r
}
fn main() {
    let mut seed: i64 = std::hint::black_box(42);
    let mut nums = vec![0i64];
    for _ in 1..20000 { seed = (seed * 1103515245 + 12345) % 2147483648; nums.push(seed % 1000000); }
    let s = qs(nums);
    println!("{}\n{}", s[0], s[19999]);
}
