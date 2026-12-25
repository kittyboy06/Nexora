use std::time::Duration;

use nexora_agent::fleet::{DagNode, FleetCoordinator, TaskDag};
use nexora_agent::rag::RagPipeline;
use nexora_agent::runtime::parse_tool_call;
use nexora_agent::tools::ToolRegistry;
use nexora_agent::AgentRuntime;
use nexora_core::{AppConfig, Database, RiskTier, WindowFocusGuard};

#[tokio::test]
async fn tiered_eval_easy_medium_hard_routing_and_security() {
    let db = Database::open_in_memory().unwrap();
    let rag = RagPipeline::new(db.clone());
    rag.index_tools(&ToolRegistry::list_tools()).unwrap();

    // Easy: workspace file listing
    let easy_tools = rag.retrieve_tools("list files in workspace", 6).unwrap();
    assert!(easy_tools.iter().any(|t| t.source_path == "tool://fs_list"));

    // Medium: external drive inspection via terminal
    let med_tools = rag.retrieve_tools("Display all the folders in d drive", 6).unwrap();
    assert!(med_tools.iter().any(|t| t.source_path == "tool://terminal"));

    // Medium: system telemetry & CSV query
    let sys_tools = rag.retrieve_tools("check CPU and RAM usage", 6).unwrap();
    assert!(sys_tools.iter().any(|t| t.source_path == "tool://system_info"));
    let csv_tools = rag.retrieve_tools("query rows from csv file", 6).unwrap();
    assert!(csv_tools.iter().any(|t| t.source_path == "tool://csv_query"));

    // Hard: fenced tool call parsing + fail-closed Tier 2 approval
    let fenced = "Thinking...\n<tool_call>\n```json\n{\"tool\":\"terminal\",\"args\":{\"command\":\"dir D:\\\\\"}}\n```\n</tool_call>";
    let parsed = parse_tool_call(fenced).unwrap();
    assert_eq!(parsed.tool, "terminal");

    let cfg = AppConfig::load_default().unwrap();
    let runtime = AgentRuntime::new(cfg, db);
    let approved = runtime
        .authorize_tool("terminal", RiskTier::Tier2DestructiveOrExternal, "dir D:\\", Duration::from_millis(20), |_| {})
        .await
        .unwrap();
    assert!(!approved);

    // Hard: Multi-agent DAG wave execution
    let dag = TaskDag {
        nodes: vec![
            DagNode { id: "a".into(), role: "researcher".into(), prompt: "scan".into(), depends_on: vec![] },
            DagNode { id: "b".into(), role: "coder".into(), prompt: "summarize".into(), depends_on: vec!["a".into()] },
        ],
    };
    let res = FleetCoordinator::execute(&dag, |n, _| async move { Ok(n.id) }).await.unwrap();
    assert_eq!(res.get("b").map(String::as_str), Some("b"));

    // Security: WindowFocusGuard blocks credential prompts
    assert!(WindowFocusGuard::check_target("1Password").is_err());
    assert!(WindowFocusGuard::check_target("Windows Security").is_err());
    assert!(WindowFocusGuard::check_target("Notepad").is_ok());
}
