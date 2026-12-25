use nexora_domain::{Evidence, StepId};
use thiserror::Error;

#[derive(Debug, Error, PartialEq, Eq)]
pub enum VerificationError {
    #[error("missing verified evidence for step {0}")]
    MissingStepEvidence(StepId),

    #[error("missing verified evidence for objective")]
    MissingObjectiveEvidence,
}

/// Completion gate: a model's claim of success is never accepted without verified evidence.
#[derive(Debug, Default, Clone)]
pub struct CompletionGate;

impl CompletionGate {
    pub fn verify_step(&self, step_id: StepId, evidence: &[Evidence]) -> Result<(), VerificationError> {
        let has_verified = evidence
            .iter()
            .any(|e| e.step_id == Some(step_id) && e.verified);
        if has_verified {
            Ok(())
        } else {
            Err(VerificationError::MissingStepEvidence(step_id))
        }
    }

    pub fn verify_objective(&self, evidence: &[Evidence]) -> Result<(), VerificationError> {
        if evidence.iter().any(|e| e.verified) {
            Ok(())
        } else {
            Err(VerificationError::MissingObjectiveEvidence)
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use chrono::Utc;
    use nexora_domain::{EvidenceId, ObjectiveId};

    #[test]
    fn blocks_completion_without_verified_evidence() {
        let gate = CompletionGate;
        let step_id = StepId::new();
        assert!(matches!(
            gate.verify_step(step_id, &[]),
            Err(VerificationError::MissingStepEvidence(_))
        ));

        let ev = Evidence {
            id: EvidenceId::new(),
            objective_id: ObjectiveId::new(),
            step_id: Some(step_id),
            kind: "tool.fs.read".into(),
            summary: "Read file".into(),
            artifact_id: None,
            verified: true,
            created_at: Utc::now(),
        };
        assert!(gate.verify_step(step_id, &[ev]).is_ok());
    }
}
