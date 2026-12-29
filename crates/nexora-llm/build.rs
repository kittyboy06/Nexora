fn main() {
    println!("cargo::rustc-check-cfg=cfg(has_embedded_llama)");
    let zip_path = std::path::Path::new("embedded/llama-runtime.zip");
    println!("cargo::rerun-if-changed=embedded/llama-runtime.zip");
    if zip_path.is_file() {
        println!("cargo::rustc-cfg=has_embedded_llama");
    }
}
