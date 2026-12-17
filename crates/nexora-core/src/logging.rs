/// Redact common secret patterns (API keys, bearer tokens, Hugging Face/GitHub tokens)
/// before writing strings to logs or diagnostic payloads.
pub fn scrub_secrets(input: &str) -> String {
    let mut out = String::with_capacity(input.len());
    let mut i = 0;
    let bytes = input.as_bytes();

    while i < bytes.len() {
        // Match prefixes like "sk-", "hf_", "ghp_", "gho_", "Bearer "
        let rest = &input[i..];
        if let Some(prefix_len) = match_secret_prefix(rest) {
            out.push_str(&rest[..prefix_len]);
            out.push_str("[REDACTED]");
            i += prefix_len;
            while i < bytes.len() && is_token_char(bytes[i]) {
                i += 1;
            }
            continue;
        }

        // Advance by one UTF-8 character.
        let ch = rest.chars().next().expect("non-empty slice");
        out.push(ch);
        i += ch.len_utf8();
    }

    out
}

fn match_secret_prefix(s: &str) -> Option<usize> {
    for prefix in ["Bearer ", "bearer ", "sk-", "hf_", "ghp_", "gho_", "github_pat_"] {
        if s.starts_with(prefix) && s.len() > prefix.len() {
            let next = s.as_bytes()[prefix.len()];
            if is_token_char(next) {
                return Some(prefix.len());
            }
        }
    }
    None
}

fn is_token_char(b: u8) -> bool {
    b.is_ascii_alphanumeric() || matches!(b, b'-' | b'_' | b'.' | b'=' | b'+' | b'/')
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn scrubs_known_secret_prefixes() {
        let raw = "auth failed for Bearer eyJhbGciOi.123.xyz with hf_AbCdEf123456 and sk-proj_999";
        let scrubbed = scrub_secrets(raw);
        assert!(!scrubbed.contains("eyJhbGciOi"));
        assert!(!scrubbed.contains("AbCdEf123456"));
        assert!(!scrubbed.contains("proj_999"));
        assert!(scrubbed.contains("Bearer [REDACTED]"));
        assert!(scrubbed.contains("hf_[REDACTED]"));
        assert!(scrubbed.contains("sk-[REDACTED]"));
    }

    #[test]
    fn leaves_normal_text_untouched() {
        let raw = "Loaded model llama-3.2-3b.gguf in 42ms";
        assert_eq!(scrub_secrets(raw), raw);
    }
}
