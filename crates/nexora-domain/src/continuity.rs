use crate::{ConversationId, MemoryId, MessageId, ObjectiveId, StepId};
use chrono::{DateTime, Utc};
use serde::{Deserialize, Serialize};
use std::fmt;

/// Immutable conversation thread metadata (04 — Conversation Archive).
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Conversation {
    pub id: ConversationId,
    pub title: String,
    pub exclude_from_learning: bool,
    pub archived: bool,
    pub deleted: bool,
    pub created_at: DateTime<Utc>,
    pub updated_at: DateTime<Utc>,
}

/// Factual archived message record. Summaries never overwrite source messages.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ArchiveMessage {
    pub id: MessageId,
    pub conversation_id: ConversationId,
    pub seq_order: i64,
    pub role: String,
    pub content: String,
    pub objective_id: Option<ObjectiveId>,
    pub step_id: Option<StepId>,
    pub model_id: Option<String>,
    pub deleted: bool,
    pub created_at: DateTime<Utc>,
}

/// Personalization categories (05 — Personalization & Learning Engine).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum MemoryCategory {
    ExplicitPreference,
    UserInstruction,
    ProjectContext,
    Correction,
    Experience,
    TentativeInference,
}

impl fmt::Display for MemoryCategory {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        let s = match self {
            Self::ExplicitPreference => "explicit_preference",
            Self::UserInstruction => "user_instruction",
            Self::ProjectContext => "project_context",
            Self::Correction => "correction",
            Self::Experience => "experience",
            Self::TentativeInference => "tentative_inference",
        };
        f.write_str(s)
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum MemorySourceType {
    Explicit,
    Inferred,
    Verified,
}

impl fmt::Display for MemorySourceType {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        let s = match self {
            Self::Explicit => "explicit",
            Self::Inferred => "inferred",
            Self::Verified => "verified",
        };
        f.write_str(s)
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum MemoryScope {
    Global,
    Project,
    Task,
}

impl fmt::Display for MemoryScope {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        let s = match self {
            Self::Global => "global",
            Self::Project => "project",
            Self::Task => "task",
        };
        f.write_str(s)
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum MemoryStatus {
    Candidate,
    Active,
    Superseded,
    Rejected,
}

impl fmt::Display for MemoryStatus {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        let s = match self {
            Self::Candidate => "candidate",
            Self::Active => "active",
            Self::Superseded => "superseded",
            Self::Rejected => "rejected",
        };
        f.write_str(s)
    }
}

/// Durable personalization item with provenance, confidence, scope, and version.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct MemoryItem {
    pub id: MemoryId,
    pub category: MemoryCategory,
    pub statement: String,
    pub source_type: MemorySourceType,
    pub source_ref: Option<String>,
    pub confidence: f64,
    pub scope: MemoryScope,
    pub scope_ref: Option<String>,
    pub status: MemoryStatus,
    pub version: i64,
    pub superseded_by: Option<MemoryId>,
    pub created_at: DateTime<Utc>,
    pub updated_at: DateTime<Utc>,
    pub last_confirmed_at: Option<DateTime<Utc>>,
}

/// Behavioral Brain rule (06 — Behavioral Brain & Policy Engine).
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct PolicyRule {
    pub id: String,
    pub title: String,
    pub domain: String,
    pub statement: String,
    pub effect: String,
    pub priority: i32,
    pub scope: String,
    pub enabled: bool,
    pub immutable: bool,
    pub version: i64,
    pub rationale: String,
    pub created_at: DateTime<Utc>,
    pub updated_at: DateTime<Utc>,
}
