use crate::DomainError;
use serde::{Deserialize, Serialize};
use std::fmt;

/// Objective lifecycle states defined in 03 — Autonomous Orchestrator & Task Lifecycle.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum ObjectiveState {
    Created,
    Clarifying,
    Planning,
    AwaitingPlanApproval,
    Ready,
    Running,
    Paused,
    WaitingApproval,
    Blocked,
    Verifying,
    Completed,
    PartiallyCompleted,
    Unverified,
    Failed,
    Cancelled,
}

impl ObjectiveState {
    pub fn is_terminal(self) -> bool {
        matches!(
            self,
            Self::Completed | Self::PartiallyCompleted | Self::Unverified | Self::Failed | Self::Cancelled
        )
    }

    pub fn can_transition_to(self, next: Self) -> bool {
        if self == next {
            return false;
        }
        use ObjectiveState::*;
        match self {
            Created => matches!(next, Clarifying | Planning | Ready | Cancelled | Failed),
            Clarifying => matches!(next, Planning | Cancelled | Failed),
            Planning => matches!(next, AwaitingPlanApproval | Ready | Blocked | Failed | Cancelled),
            AwaitingPlanApproval => matches!(next, Ready | Planning | Cancelled | Failed),
            Ready => matches!(next, Running | Paused | WaitingApproval | Blocked | Cancelled),
            Running => matches!(
                next,
                Paused | WaitingApproval | Blocked | Verifying | Planning | Failed | Cancelled
            ),
            Paused => matches!(next, Ready | Running | Cancelled),
            WaitingApproval => matches!(next, Ready | Running | Paused | Blocked | Cancelled | Failed),
            Blocked => matches!(next, Ready | Planning | Paused | Failed | Cancelled),
            Verifying => matches!(
                next,
                Completed | PartiallyCompleted | Unverified | Failed | Planning | Cancelled
            ),
            Completed | PartiallyCompleted | Unverified | Failed | Cancelled => false,
        }
    }

    pub fn transition_to(self, next: Self) -> Result<Self, DomainError> {
        if self.can_transition_to(next) {
            Ok(next)
        } else {
            Err(DomainError::InvalidObjectiveTransition {
                from: self.to_string(),
                to: next.to_string(),
            })
        }
    }
}

impl fmt::Display for ObjectiveState {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        let s = match self {
            Self::Created => "created",
            Self::Clarifying => "clarifying",
            Self::Planning => "planning",
            Self::AwaitingPlanApproval => "awaiting_plan_approval",
            Self::Ready => "ready",
            Self::Running => "running",
            Self::Paused => "paused",
            Self::WaitingApproval => "waiting_approval",
            Self::Blocked => "blocked",
            Self::Verifying => "verifying",
            Self::Completed => "completed",
            Self::PartiallyCompleted => "partially_completed",
            Self::Unverified => "unverified",
            Self::Failed => "failed",
            Self::Cancelled => "cancelled",
        };
        f.write_str(s)
    }
}

/// Step lifecycle states defined in 03 — Autonomous Orchestrator & Task Lifecycle.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum StepState {
    Pending,
    Ready,
    Running,
    WaitingApproval,
    Blocked,
    Unverified,
    Succeeded,
    Failed,
    Skipped,
    Cancelled,
}

impl StepState {
    pub fn is_terminal(self) -> bool {
        matches!(
            self,
            Self::Succeeded | Self::Failed | Self::Skipped | Self::Cancelled | Self::Unverified
        )
    }

    pub fn can_transition_to(self, next: Self) -> bool {
        if self == next {
            return false;
        }
        use StepState::*;
        match self {
            Pending => matches!(next, Ready | Blocked | Skipped | Cancelled),
            Ready => matches!(next, Running | WaitingApproval | Blocked | Skipped | Cancelled),
            Running => matches!(
                next,
                WaitingApproval | Blocked | Unverified | Succeeded | Failed | Cancelled
            ),
            WaitingApproval => matches!(next, Ready | Running | Blocked | Cancelled | Failed),
            Blocked => matches!(next, Ready | Skipped | Failed | Cancelled),
            Unverified => matches!(next, Succeeded | Failed | Ready),
            Succeeded | Failed | Skipped | Cancelled => false,
        }
    }

    pub fn transition_to(self, next: Self) -> Result<Self, DomainError> {
        if self.can_transition_to(next) {
            Ok(next)
        } else {
            Err(DomainError::InvalidStepTransition {
                from: self.to_string(),
                to: next.to_string(),
            })
        }
    }
}

impl fmt::Display for StepState {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        let s = match self {
            Self::Pending => "pending",
            Self::Ready => "ready",
            Self::Running => "running",
            Self::WaitingApproval => "waiting_approval",
            Self::Blocked => "blocked",
            Self::Unverified => "unverified",
            Self::Succeeded => "succeeded",
            Self::Failed => "failed",
            Self::Skipped => "skipped",
            Self::Cancelled => "cancelled",
        };
        f.write_str(s)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn objective_happy_path_transitions() {
        let s = ObjectiveState::Created;
        let s = s.transition_to(ObjectiveState::Planning).unwrap();
        let s = s.transition_to(ObjectiveState::AwaitingPlanApproval).unwrap();
        let s = s.transition_to(ObjectiveState::Ready).unwrap();
        let s = s.transition_to(ObjectiveState::Running).unwrap();
        let s = s.transition_to(ObjectiveState::Verifying).unwrap();
        let s = s.transition_to(ObjectiveState::Completed).unwrap();
        assert!(s.is_terminal());
    }

    #[test]
    fn objective_rejects_skipping_to_completed() {
        let err = ObjectiveState::Created.transition_to(ObjectiveState::Completed).unwrap_err();
        assert!(matches!(err, DomainError::InvalidObjectiveTransition { .. }));
    }

    #[test]
    fn terminal_objective_cannot_transition() {
        assert!(!ObjectiveState::Completed.can_transition_to(ObjectiveState::Running));
        assert!(!ObjectiveState::Cancelled.can_transition_to(ObjectiveState::Ready));
    }

    #[test]
    fn step_state_transitions() {
        let s = StepState::Pending
            .transition_to(StepState::Ready)
            .unwrap()
            .transition_to(StepState::Running)
            .unwrap()
            .transition_to(StepState::Succeeded)
            .unwrap();
        assert!(s.is_terminal());
        assert!(StepState::Pending.transition_to(StepState::Succeeded).is_err());
    }
}
