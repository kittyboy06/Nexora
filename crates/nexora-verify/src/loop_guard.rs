use serde_json::Value;
use std::collections::HashMap;
use thiserror::Error;

#[derive(Debug, Error, PartialEq, Eq)]
pub enum LoopGuardError {
    #[error("iteration budget exceeded ({max} steps)")]
    BudgetExceeded { max: usize },

    #[error("repeated identical action detected for '{action}' ({count} times)")]
    RepeatedAction { action: String, count: usize },
}

/// Detects repeated identical actions and enforces per-step/per-task iteration budgets.
#[derive(Debug, Clone)]
pub struct LoopGuard {
    max_iterations: usize,
    max_repeats: usize,
    iterations: usize,
    fingerprints: HashMap<String, usize>,
}

impl LoopGuard {
    pub fn new(max_iterations: usize, max_repeats: usize) -> Self {
        Self {
            max_iterations,
            max_repeats,
            iterations: 0,
            fingerprints: HashMap::new(),
        }
    }

    pub fn record_action(&mut self, tool_id: &str, args: &Value) -> Result<(), LoopGuardError> {
        self.iterations += 1;
        if self.iterations > self.max_iterations {
            return Err(LoopGuardError::BudgetExceeded {
                max: self.max_iterations,
            });
        }

        let fp = format!("{tool_id}:{args}");
        let count = self.fingerprints.entry(fp).or_insert(0);
        *count += 1;
        if *count > self.max_repeats {
            return Err(LoopGuardError::RepeatedAction {
                action: tool_id.to_string(),
                count: *count,
            });
        }
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn stops_repeated_identical_actions() {
        let mut guard = LoopGuard::new(10, 2);
        assert!(guard.record_action("fs.read", &json!({"path": "a.txt"})).is_ok());
        assert!(guard.record_action("fs.read", &json!({"path": "a.txt"})).is_ok());
        let err = guard
            .record_action("fs.read", &json!({"path": "a.txt"}))
            .unwrap_err();
        assert!(matches!(err, LoopGuardError::RepeatedAction { .. }));
    }
}
