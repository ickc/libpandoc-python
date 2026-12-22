// Where the extension finds libpandoc at run time: as libpandoc-sys decided
// ($LIBPANDOC_RPATH, else where it found the library).
fn main() {
    println!("cargo:rerun-if-env-changed=DEP_PANDOC_RPATH");
    if let Ok(rpath) = std::env::var("DEP_PANDOC_RPATH")
        && !rpath.is_empty()
        && std::env::var("CARGO_CFG_TARGET_OS").as_deref() != Ok("windows")
    {
        println!("cargo:rustc-link-arg=-Wl,-rpath,{rpath}");
    }
}
