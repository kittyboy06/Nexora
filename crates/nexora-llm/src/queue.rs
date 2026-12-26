use std::{
    collections::{HashMap, VecDeque},
    sync::{Arc, Mutex},
};
use tokio::sync::oneshot;

struct QueueState {
    busy: bool,
    user_order: VecDeque<String>,
    waiters: HashMap<String, VecDeque<oneshot::Sender<()>>>,
}

/// Fair round-robin host GPU inference queue across users.
/// Prevents one user from starving others while maintaining strict per-request isolation.
#[derive(Clone)]
pub struct FairInferenceQueue {
    state: Arc<Mutex<QueueState>>,
}

pub struct FairPermit {
    state: Arc<Mutex<QueueState>>,
}

impl Drop for FairPermit {
    fn drop(&mut self) {
        let mut st = self.state.lock().expect("fair inference queue mutex poisoned");
        while let Some(next_user) = st.user_order.pop_front() {
            if let Some(q) = st.waiters.get_mut(&next_user) {
                while let Some(tx) = q.pop_front() {
                    let has_more = !q.is_empty();
                    if tx.send(()).is_ok() {
                        if has_more {
                            st.user_order.push_back(next_user);
                        } else {
                            st.waiters.remove(&next_user);
                        }
                        return;
                    }
                }
                st.waiters.remove(&next_user);
            }
        }
        st.busy = false;
    }
}

impl Default for FairInferenceQueue {
    fn default() -> Self {
        Self::new()
    }
}

impl FairInferenceQueue {
    pub fn new() -> Self {
        Self {
            state: Arc::new(Mutex::new(QueueState {
                busy: false,
                user_order: VecDeque::new(),
                waiters: HashMap::new(),
            })),
        }
    }

    pub async fn acquire(&self, user_id: &str) -> FairPermit {
        let rx_opt = {
            let mut st = self.state.lock().expect("fair inference queue mutex poisoned");
            if !st.busy {
                st.busy = true;
                None
            } else {
                let (tx, rx) = oneshot::channel();
                let entry = st.waiters.entry(user_id.to_string()).or_default();
                let is_new_user = entry.is_empty();
                entry.push_back(tx);
                if is_new_user {
                    st.user_order.push_back(user_id.to_string());
                }
                Some(rx)
            }
        };

        if let Some(rx) = rx_opt {
            let _ = rx.await;
        }

        FairPermit {
            state: self.state.clone(),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[tokio::test]
    async fn schedules_round_robin_fairly_across_users() {
        let q = FairInferenceQueue::new();
        let p0 = q.acquire("alice").await;

        let order = Arc::new(Mutex::new(Vec::new()));
        let mut handles = Vec::new();

        for (user, tag) in [("alice", "a1"), ("alice", "a2"), ("bob", "b1")] {
            let q2 = q.clone();
            let o2 = order.clone();
            handles.push(tokio::spawn(async move {
                let _p = q2.acquire(user).await;
                o2.lock().unwrap().push(tag);
            }));
            tokio::task::yield_now().await;
        }

        drop(p0);
        for h in handles {
            h.await.unwrap();
        }

        let seq = order.lock().unwrap().clone();
        // Alice queued first, then Bob, then Alice's second request
        assert_eq!(seq, vec!["a1", "b1", "a2"]);
    }
}
