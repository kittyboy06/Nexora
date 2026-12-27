use crate::{auth::AuthenticatedUser, router::AppState};
use axum::{
    extract::{
        ws::{Message, WebSocket, WebSocketUpgrade},
        Query, State,
    },
    response::IntoResponse,
    Extension,
};
use nexora_domain::ObjectiveId;
use serde::Deserialize;

#[derive(Debug, Deserialize)]
pub struct WsEventsQuery {
    #[serde(default)]
    pub since_sequence: i64,
    pub objective_id: Option<ObjectiveId>,
}

pub async fn events_ws_handler(
    ws: WebSocketUpgrade,
    State(state): State<AppState>,
    Extension(user): Extension<AuthenticatedUser>,
    Query(query): Query<WsEventsQuery>,
) -> impl IntoResponse {
    ws.on_upgrade(move |socket| handle_socket(socket, state, user, query))
}

async fn handle_socket(
    mut socket: WebSocket,
    state: AppState,
    user: AuthenticatedUser,
    query: WsEventsQuery,
) {
    let Ok(orch) = state.orchestrator_for(&user) else {
        return;
    };
    let mut rx = orch.subscribe_events();
    let mut sync_rx = state.subscribe_user_sync(&user.user_id);
    let mut last_seq = query.since_sequence;

    // 1. Replay persisted events since `since_sequence`
    if let Ok(missed) = orch.replay_events(last_seq, query.objective_id, 500) {
        for ev in missed {
            if ev.sequence > last_seq {
                last_seq = ev.sequence;
            }
            if let Ok(text) = serde_json::to_string(&ev)
                && socket.send(Message::Text(text.into())).await.is_err()
            {
                return;
            }
        }
    }

    // 2. Stream live events and cross-device user sync notifications
    loop {
        tokio::select! {
            res = rx.recv() => {
                let Ok(ev) = res else { break; };
                if ev.sequence <= last_seq {
                    continue;
                }
                if let Some(filter_oid) = query.objective_id
                    && ev.objective_id != Some(filter_oid)
                {
                    continue;
                }
                last_seq = ev.sequence;
                if let Ok(text) = serde_json::to_string(&ev)
                    && socket.send(Message::Text(text.into())).await.is_err()
                {
                    break;
                }
            }
            res = sync_rx.recv() => {
                let Ok(kind) = res else { continue; };
                let payload = serde_json::json!({ "type": "user_sync", "kind": kind }).to_string();
                if socket.send(Message::Text(payload.into())).await.is_err() {
                    break;
                }
            }
        }
    }
}
