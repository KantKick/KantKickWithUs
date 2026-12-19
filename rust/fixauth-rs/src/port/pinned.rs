//! The clock and random numbers the original saw while rust-anything recorded it.
//!
//! Written by `rust-anything record --pin-clock`. Declare it with `mod pinned;` in `port.rs`,
//! then call `pinned::now_secs()` where the original reads the clock.

#![allow(dead_code)]

use std::cell::Cell;
use std::time::{SystemTime, UNIX_EPOCH};

thread_local! {
    static STATE: Cell<(Option<u64>, u32, bool)> = const { Cell::new((None, 0, false)) };
}

fn var<T: std::str::FromStr>(name: &str) -> Option<T> {
    std::env::var(name).ok()?.parse().ok()
}

fn real_ms() -> f64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map_or(0.0, |d| d.as_secs_f64() * 1000.0)
}

pub fn now_ms() -> f64 {
    var::<i64>("RUST_ANYTHING_NOW_MS").map_or_else(|| real_ms().floor(), |ms| ms as f64)
}

pub fn now_secs() -> f64 {
    var::<i64>("RUST_ANYTHING_NOW_MS").map_or_else(|| real_ms() / 1000.0, |ms| ms as f64 / 1000.0)
}

pub fn next_u32() -> u32 {
    let seed = var::<u32>("RUST_ANYTHING_SEED");
    let case = var::<u64>("RUST_ANYTHING_CASE");
    STATE.with(|cell| {
        let (last_case, mut state, started) = cell.get();
        if !started || (seed.is_some() && case != last_case) {
            state = seed.unwrap_or_else(|| real_ms().to_bits() as u32);
        }
        state = state.wrapping_add(0x6D2B_79F5);
        let mut t = (state ^ (state >> 15)).wrapping_mul(state | 1);
        t ^= t.wrapping_add((t ^ (t >> 7)).wrapping_mul(t | 61));
        cell.set((case, state, true));
        t ^ (t >> 14)
    })
}

pub fn random() -> f64 {
    f64::from(next_u32()) / 4_294_967_296.0
}
