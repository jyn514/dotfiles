use std::fs;

fn main() {
    println!("cargo:rerun-if-changed=Cargo.toml");
    let manifest = fs::read_to_string("Cargo.toml").expect("read tic-proxy Cargo.toml");
    let manifest: toml::Table = manifest.parse().expect("parse tic-proxy Cargo.toml");
    let revision = manifest
        .get("dependencies")
        .and_then(|deps| deps.get("ticgit"))
        .and_then(|ticgit| ticgit.get("rev"))
        .and_then(toml::Value::as_str)
        .filter(|rev| {
            rev.len() == 40 && rev.bytes().all(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f'))
        })
        .expect("dependencies.ticgit.rev must be a full lowercase commit hash");
    println!("cargo:rustc-env=TIC_PROXY_NATIVE_REVISION={revision}");
}
