use std::collections::{HashMap, HashSet};

use serde::{Deserialize, Serialize};
use tokio::task::JoinSet;

use nexora_core::{NexoraError, Result};

/// A single node in a multi-agent execution DAG.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct DagNode {
    pub id: String,
    pub role: String,
    pub prompt: String,
    #[serde(default)]
    pub depends_on: Vec<String>,
}

/// Validated Directed Acyclic Graph of agent subtasks.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct TaskDag {
    pub nodes: Vec<DagNode>,
}

impl TaskDag {
    /// Validate that all dependencies exist and the graph has no cycles (Kahn's algorithm).
    pub fn validate(&self) -> Result<Vec<Vec<String>>> {
        let mut by_id: HashMap<&str, &DagNode> = HashMap::new();
        for node in &self.nodes {
            if node.id.trim().is_empty() {
                return Err(NexoraError::Config("DAG node id cannot be empty".into()));
            }
            if by_id.insert(node.id.as_str(), node).is_some() {
                return Err(NexoraError::Config(format!("Duplicate DAG node id: {}", node.id)));
            }
        }

        let mut indegree: HashMap<&str, usize> = HashMap::new();
        let mut dependents: HashMap<&str, Vec<&str>> = HashMap::new();
        for node in &self.nodes {
            indegree.entry(node.id.as_str()).or_insert(0);
            for dep in &node.depends_on {
                if !by_id.contains_key(dep.as_str()) {
                    return Err(NexoraError::Config(format!(
                        "DAG node '{}' depends on missing node '{}'",
                        node.id, dep
                    )));
                }
                *indegree.entry(node.id.as_str()).or_insert(0) += 1;
                dependents.entry(dep.as_str()).or_default().push(node.id.as_str());
            }
        }

        let mut waves = Vec::new();
        let mut ready: Vec<&str> = indegree
            .iter()
            .filter_map(|(&id, &deg)| if deg == 0 { Some(id) } else { None })
            .collect();
        ready.sort_unstable();

        let mut visited = HashSet::new();
        while !ready.is_empty() {
            let wave: Vec<String> = ready.iter().map(|s| (*s).to_string()).collect();
            let mut next_ready = Vec::new();
            for id in ready {
                visited.insert(id);
                if let Some(children) = dependents.get(id) {
                    for &child in children {
                        if let Some(deg) = indegree.get_mut(child) {
                            *deg -= 1;
                            if *deg == 0 {
                                next_ready.push(child);
                            }
                        }
                    }
                }
            }
            next_ready.sort_unstable();
            waves.push(wave);
            ready = next_ready;
        }

        if visited.len() != self.nodes.len() {
            return Err(NexoraError::Config("DAG contains a dependency cycle".into()));
        }

        Ok(waves)
    }
}

/// Coordinates wave-by-wave parallel execution of a [`TaskDag`].
pub struct FleetCoordinator;

impl FleetCoordinator {
    /// Execute a validated DAG wave-by-wave, passing upstream outputs to downstream nodes.
    pub async fn execute<F, Fut>(dag: &TaskDag, runner: F) -> Result<HashMap<String, String>>
    where
        F: Fn(DagNode, String) -> Fut + Clone + Send + Sync + 'static,
        Fut: std::future::Future<Output = Result<String>> + Send + 'static,
    {
        let waves = dag.validate()?;
        let node_map: HashMap<String, DagNode> = dag
            .nodes
            .iter()
            .cloned()
            .map(|n| (n.id.clone(), n))
            .collect();
        let mut outputs: HashMap<String, String> = HashMap::new();

        for wave in waves {
            let mut set = JoinSet::new();
            for node_id in wave {
                let node = node_map[&node_id].clone();
                let mut upstream = String::new();
                for dep in &node.depends_on {
                    if let Some(out) = outputs.get(dep) {
                        upstream.push_str(&format!("<upstream_context node=\"{dep}\">\n{out}\n</upstream_context>\n"));
                    }
                }
                let r = runner.clone();
                set.spawn(async move {
                    let res = r(node.clone(), upstream).await;
                    (node.id, res)
                });
            }

            while let Some(joined) = set.join_next().await {
                let (id, res) = joined.map_err(|e| NexoraError::Llm(format!("Fleet task panicked: {e}")))?;
                outputs.insert(id, res?);
            }
        }

        Ok(outputs)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn rejects_cyclic_dag() {
        let dag = TaskDag {
            nodes: vec![
                DagNode { id: "a".into(), role: "researcher".into(), prompt: "1".into(), depends_on: vec!["b".into()] },
                DagNode { id: "b".into(), role: "coder".into(), prompt: "2".into(), depends_on: vec!["a".into()] },
            ],
        };
        assert!(dag.validate().is_err());
    }

    #[tokio::test]
    async fn executes_dag_in_topological_waves() {
        let dag = TaskDag {
            nodes: vec![
                DagNode { id: "fetch".into(), role: "researcher".into(), prompt: "get".into(), depends_on: vec![] },
                DagNode { id: "lint".into(), role: "reviewer".into(), prompt: "check".into(), depends_on: vec![] },
                DagNode { id: "synth".into(), role: "coder".into(), prompt: "merge".into(), depends_on: vec!["fetch".into(), "lint".into()] },
            ],
        };
        let out = FleetCoordinator::execute(&dag, |node, upstream| async move {
            if node.id == "synth" {
                assert!(upstream.contains("fetch"));
                assert!(upstream.contains("lint"));
            }
            Ok(format!("done:{}", node.id))
        })
        .await
        .unwrap();
        assert_eq!(out.get("synth").map(String::as_str), Some("done:synth"));
    }
}
