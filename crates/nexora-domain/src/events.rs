use crate::{ConversationId, CorrelationId, EventId, ObjectiveId};
use chrono::{DateTime, Utc};
use serde::{Deserialize, Serialize};
use serde_json::Value;

pub const EVENT_SCHEMA_VERSION: u32 = 1;

/// Canonical durable event envelope from 13 — Storage, Data Model & Event System.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct EventEnvelope {
    pub event_id: EventId,
    pub event_type: String,
    pub schema_version: u32,
    pub occurred_at: DateTime<Utc>,
    pub producer: String,
    pub aggregate_type: String,
    pub aggregate_id: String,
    pub objective_id: Option<ObjectiveId>,
    pub conversation_id: Option<ConversationId>,
    pub correlation_id: CorrelationId,
    pub sequence: i64,
    pub payload: Value,
}

/// Input used before persistence assigns the monotonic `sequence` number.
#[derive(Debug, Clone)]
pub struct NewEvent {
    pub event_id: EventId,
    pub event_type: String,
    pub occurred_at: DateTime<Utc>,
    pub producer: String,
    pub aggregate_type: String,
    pub aggregate_id: String,
    pub objective_id: Option<ObjectiveId>,
    pub conversation_id: Option<ConversationId>,
    pub correlation_id: CorrelationId,
    pub payload: Value,
}

impl NewEvent {
    pub fn new(
        event_type: impl Into<String>,
        producer: impl Into<String>,
        aggregate_type: impl Into<String>,
        aggregate_id: impl Into<String>,
        objective_id: Option<ObjectiveId>,
        correlation_id: CorrelationId,
        payload: Value,
    ) -> Self {
        Self {
            event_id: EventId::new(),
            event_type: event_type.into(),
            occurred_at: Utc::now(),
            producer: producer.into(),
            aggregate_type: aggregate_type.into(),
            aggregate_id: aggregate_id.into(),
            objective_id,
            conversation_id: None,
            correlation_id,
            payload,
        }
    }
}
