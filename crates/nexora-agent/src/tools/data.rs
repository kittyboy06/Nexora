use std::path::Path;

use serde_json::{Map, Value, json};

use nexora_core::{NexoraError, Result};

use crate::tools::FilesystemTool;

/// Pure-Rust CSV & PDF structured data extraction tools (jailed to workspace).
pub struct DataTools;

impl DataTools {
    /// Query rows from a workspace CSV file with an optional case-insensitive substring filter.
    pub fn csv_query(workspace: &Path, rel_path: &Path, filter: Option<&str>, limit: usize) -> Result<String> {
        let raw = FilesystemTool::new(workspace)?.read_file(rel_path)?;
        let mut rdr = csv::Reader::from_reader(raw.as_bytes());
        let headers = rdr
            .headers()
            .map_err(|e| NexoraError::Config(format!("Invalid CSV headers: {e}")))?
            .clone();

        let filter_lower = filter.map(|f| f.trim().to_lowercase()).filter(|f| !f.is_empty());
        let max_rows = limit.clamp(1, 200);
        let mut rows = Vec::new();

        for record in rdr.records() {
            let rec = record.map_err(|e| NexoraError::Config(format!("CSV parse error: {e}")))?;
            if let Some(ref needle) = filter_lower {
                let matched = rec.iter().any(|cell| cell.to_lowercase().contains(needle));
                if !matched {
                    continue;
                }
            }
            let mut obj = Map::new();
            for (idx, val) in rec.iter().enumerate() {
                let key = headers.get(idx).unwrap_or("col").to_string();
                obj.insert(key, Value::String(val.to_string()));
            }
            rows.push(Value::Object(obj));
            if rows.len() >= max_rows {
                break;
            }
        }

        Ok(serde_json::to_string_pretty(&json!({
            "headers": headers.iter().collect::<Vec<_>>(),
            "count": rows.len(),
            "rows": rows,
        }))?)
    }

    /// Extract page-by-page structured text lines from a workspace PDF file.
    pub fn pdf_extract(workspace: &Path, rel_path: &Path) -> Result<String> {
        FilesystemTool::new(workspace)?.read_document(rel_path)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn csv_query_filters_and_serializes_rows() {
        let ws = std::env::temp_dir().join(format!("nexora_csv_test_{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&ws);
        std::fs::create_dir_all(&ws).unwrap();
        std::fs::write(ws.join("data.csv"), "name,role\nAlice,admin\nBob,user\n").unwrap();

        let out = DataTools::csv_query(&ws, Path::new("data.csv"), Some("admin"), 10).unwrap();
        let val: Value = serde_json::from_str(&out).unwrap();
        assert_eq!(val["count"], 1);
        assert_eq!(val["rows"][0]["name"], "Alice");

        let _ = std::fs::remove_dir_all(&ws);
    }
}
