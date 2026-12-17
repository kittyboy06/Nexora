/// Streaming parser that separates `<think>...</think>` reasoning blocks
/// from visible assistant content, even when tags span chunk boundaries.
#[derive(Debug, Default)]
pub struct ThinkingBlockParser {
    in_thinking: bool,
    pending: String,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ParsedChunk {
    pub thinking: String,
    pub content: String,
}

impl ThinkingBlockParser {
    pub fn new() -> Self {
        Self::default()
    }

    /// Feed a streaming token/chunk and emit any complete thinking/content segments.
    pub fn push(&mut self, chunk: &str) -> ParsedChunk {
        self.pending.push_str(chunk);
        let mut thinking = String::new();
        let mut content = String::new();

        loop {
            if self.in_thinking {
                if let Some(end_idx) = self.pending.find("</think>") {
                    thinking.push_str(&self.pending[..end_idx]);
                    self.pending.drain(..end_idx + "</think>".len());
                    self.in_thinking = false;
                } else {
                    let safe_len = safe_prefix_len(&self.pending, "</think>");
                    thinking.push_str(&self.pending[..safe_len]);
                    self.pending.drain(..safe_len);
                    break;
                }
            } else if let Some(start_idx) = self.pending.find("<think>") {
                content.push_str(&self.pending[..start_idx]);
                self.pending.drain(..start_idx + "<think>".len());
                self.in_thinking = true;
            } else {
                let safe_len = safe_prefix_len(&self.pending, "<think>");
                content.push_str(&self.pending[..safe_len]);
                self.pending.drain(..safe_len);
                break;
            }
        }

        ParsedChunk { thinking, content }
    }

    /// Flush any remaining buffered text at the end of a stream.
    pub fn finish(&mut self) -> ParsedChunk {
        let rest = std::mem::take(&mut self.pending);
        if self.in_thinking {
            ParsedChunk {
                thinking: rest,
                content: String::new(),
            }
        } else {
            ParsedChunk {
                thinking: String::new(),
                content: rest,
            }
        }
    }
}

/// Return the byte index up to which `buf` cannot possibly be a prefix of `tag`,
/// ensuring we never split a multi-byte UTF-8 character or a partial tag across chunks.
fn safe_prefix_len(buf: &str, tag: &str) -> usize {
    let max_tail = tag.len().saturating_sub(1);
    let mut split = buf.len().saturating_sub(max_tail);
    while split > 0 && !buf.is_char_boundary(split) {
        split -= 1;
    }
    for pos in split..buf.len() {
        if buf.is_char_boundary(pos) && tag.starts_with(&buf[pos..]) {
            return pos;
        }
    }
    buf.len()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_split_think_tags_across_chunks() {
        let mut parser = ThinkingBlockParser::new();
        let mut thinking = String::new();
        let mut content = String::new();

        for chunk in ["<thi", "nk>step 1", " step 2</th", "ink>Final answer"] {
            let out = parser.push(chunk);
            thinking.push_str(&out.thinking);
            content.push_str(&out.content);
        }
        let tail = parser.finish();
        thinking.push_str(&tail.thinking);
        content.push_str(&tail.content);

        assert_eq!(thinking, "step 1 step 2");
        assert_eq!(content, "Final answer");
    }
}
