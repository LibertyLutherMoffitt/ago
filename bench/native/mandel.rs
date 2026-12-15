fn main() {
    let (h, w) = std::hint::black_box((200i64, 300i64));
    let mut count = 0;
    for p in 0..h {
        for q in 0..w {
            let cx = q as f64 * 3.0 / 300.0 - 2.0;
            let cy = p as f64 * 2.0 / 200.0 - 1.0;
            let (mut zx, mut zy) = (0.0f64, 0.0f64);
            let mut i = 0;
            while i < 200 && zx * zx + zy * zy < 4.0 {
                let t = zx * zx - zy * zy + cx;
                zy = 2.0 * zx * zy + cy;
                zx = t;
                i += 1;
            }
            if i == 200 { count += 1; }
        }
    }
    println!("{}", count);
}
