# NEXORA — AI Agent Tool Ecosystem

**Document type:** Technical planning specification  
**Status:** Proposal for review; architecture choices are not yet confirmed  
**Product:** NEXORA — Local Autonomous Intelligence

## 1. Purpose and scope

This document defines a proposed ecosystem of tools that AI agents can request to interact with the computer, applications, services, and data. The model reasons about a task; governed tools provide controlled capabilities to act on it.

The examples and priorities below are planning recommendations. They do not indicate that a capability or integration is already implemented or that an architecture decision has been approved.

## 2. Proposed tool categories

### 01. Computer and desktop control — Essential

Enable controlled interaction with the Windows desktop:

- Mouse movement and clicking
- Keyboard input and shortcuts
- Screen capture and visual screen understanding
- Window management and application interaction
- Clipboard access
- Multi-monitor support
- UI element detection
- Drag and drop

**Example:** “Open VS Code and create a new Python project.”

### 02. Browser and internet intelligence — Essential

Support research and website interaction:

- Web search and webpage reading
- Browser navigation
- Clicking, typing, and form filling
- Download and upload
- Tab management
- Screenshot and DOM inspection
- Website interaction
- Documentation search

**Example:** “Research the latest Qwen models and compare their benchmarks.”

### 03. Filesystem and file intelligence — Existing foundation to extend

- Create, read, edit, and delete files
- Search files and folders
- Rename, copy, and move
- PDF and document extraction
- Excel and CSV processing
- Image and video file inspection
- Archive extraction
- File conversion
- Project structure analysis

**Example:** “Find all PDF files related to machine learning and summarize them.”

### 04. Terminal and development tools — Existing foundation to extend

- PowerShell and CMD
- Python and Node.js execution
- Package installation
- Git commands
- Build and test execution
- Environment management
- Process management
- Log inspection

**Example:** “Install the dependencies and run the project.”

### 05. Software engineering tools — High priority

- Codebase exploration
- Symbol and reference search
- Code editing and multi-file refactoring
- Debugging
- Test generation and execution
- Static analysis and dependency analysis
- Documentation generation
- Architecture analysis
- Patch and diff review

**Example:** “Refactor the authentication module without breaking existing tests.”

### 06. Application integration

Potential integrations include VS Code, Android Studio, Blender, Unity, Figma, Docker, Postman, Obsidian, Notion, and other installed applications. Use APIs, CLI interfaces, application automation, or MCP integrations where available.

**Example:** “Open Blender and prepare the project for rendering.”

### 07. Git and repository intelligence

- GitHub repository search
- Clone repositories
- Branch management
- Commit creation
- Diff inspection
- Issue management
- Pull request analysis
- Release management
- Git history analysis

**Example:** “Find the bug introduced in the previous commit.”

### 08. Database and data intelligence

- SQLite, PostgreSQL, MySQL, MongoDB, and Redis
- Database queries and schema inspection
- Data transformation and visualization
- Migration generation

**Example:** “Analyse the database and find duplicate customer records.”

### 09. Memory and knowledge tools

- Save, retrieve, and update memories
- Semantic search
- Knowledge graph queries
- Conversation summarization
- Project context retrieval
- Cross-agent memory sharing
- Memory consolidation

**Example:** “Remember the architecture decisions for this project.”

### 10. Vision and image intelligence

- Image analysis and OCR
- Object detection
- Screenshot understanding
- Diagram interpretation
- Image classification and comparison
- Image generation and editing integrations

**Example:** “Inspect this screenshot and explain the error.”

### 11. Audio and video intelligence

- Speech-to-text and text-to-speech
- Audio transcription and classification
- Video frame extraction and summarization
- Subtitle generation
- Media metadata extraction
- Audio/video processing

**Example:** “Transcribe this lecture and generate structured notes.”

### 12. System and hardware intelligence

- CPU and GPU monitoring
- RAM and VRAM monitoring
- Disk usage and temperature monitoring
- Running processes and network status
- Installed software detection
- Model resource estimation
- Service management and system diagnostics

**Example:** “Check whether my GPU has enough VRAM to load this model.”

### 13. API and MCP integration

- REST API requests and GraphQL
- MCP server discovery and installation
- MCP tool discovery
- Authentication management
- API documentation reading
- Webhook and external service integration

**Example:** “Connect to Supabase and inspect my project schema.”

### 14. Scheduling and automation

- Schedule tasks and recurring workflows
- Background jobs
- File and application monitoring
- Event triggers and conditional execution
- Workflow chaining and notifications

**Example:** “Every morning, check my GitHub repositories for new issues.”

### 15. Workflow and agent coordination

- Create subtasks and delegate to agents
- Agent-to-agent communication
- Pass task context
- Coordinate parallel execution
- Collect agent results
- Resolve conflicting outputs
- Workflow orchestration and result verification

**Example:** “Ask the research agent to investigate the problem and the coding agent to implement the solution.”

## 3. Proposed implementation priorities

The sequence is a recommendation, not an approved roadmap. Existing filesystem, application control, and terminal capabilities are described as part of the Phase 3 foundation and should be extended rather than rebuilt, subject to confirmation against the current implementation.

| Priority | Tool category | Reason |
|---:|---|---|
| 1 | Browser intelligence | Research and web interaction |
| 2 | Software engineering | Repository-wide coding |
| 3 | Computer control | Real desktop autonomy |
| 4 | GitHub integration | Development workflows |
| 5 | Document intelligence | Working with user files |
| 6 | System intelligence | Hardware and runtime awareness |
| 7 | MCP integration | Expandable external capabilities |
| 8 | Database tools | Data-heavy tasks |
| 9 | Vision and OCR | Visual understanding |
| 10 | Audio/video | Multimodal capabilities |
| 11 | Memory tools | Long-term intelligence |
| 12 | Scheduling | Background autonomy |
| 13 | Workflow coordination | Multi-agent execution |

## 4. Proposed tool-source strategy

Support three candidate sources, with each source subject to registry and governance controls.

### A. Native tools

Tools written specifically for NEXORA, potentially in Python. Candidate examples: filesystem, Windows automation, system monitoring, model management, task management, and local memory.

### B. MCP tools

Discover and connect MCP servers that expose capabilities to NEXORA. Candidate examples: GitHub MCP, Figma MCP, Supabase MCP, PostgreSQL MCP, Playwright MCP, and filesystem MCP.

### C. Agent-generated tools

When an agent identifies a missing capability, it may propose a tool. Proposed workflow:

1. Identify the missing capability.
2. Generate a tool implementation.
3. Validate its schema and source.
4. Run security and permission checks.
5. Test in an isolated sandbox.
6. Request approval where required.
7. Register the tool only after validation succeeds.

Automatic generation, installation, or approval bypass is not a confirmed decision.

## 5. Proposed central registry and governance flow

```mermaid
flowchart TD
    U[User request] --> R[Agent router: select specialist and model]
    R --> D[Tool discovery and selection: relevant tools and schemas]
    D --> G[Central tool registry]
    G --> P[Execution and governance: schema validation, permissions, approval, sandboxing, logging]
    P --> X[Tool execution]
    X --> V[Tool result and verification]
    V --> R
```

The registry is a proposed control point through which native, MCP, and generated tools are exposed and executed. Models request tool use; a governed runtime performs execution.

### Proposed governance rules

- Models can request tools; they do not execute them directly.
- Agents receive only tools relevant to their task.
- Every tool has a defined input and output schema.
- Tool execution is permission-checked.
- Destructive or sensitive actions require explicit approval.
- MCP tools pass through the same governance layer as native tools.
- Tool results and external webpages are treated as untrusted input.
- Generated tools are sandboxed and tested before registry admission.
- Execution is logged for review and troubleshooting.

This proposal is intended to build on the NEXORA security architecture from Phases 1–3; implementation details should be checked against that architecture before adoption.

## 6. Proposed Tool Marketplace

Consider a dedicated **Tools** section in the NEXORA interface to make capabilities discoverable and manageable. Candidate areas:

- Installed Tools
- Discover Tools
- MCP Servers
- Custom Tools
- Generated Tools
- Tool Permissions
- Execution History

Each tool listing could show its name, description, source, permissions, supported agents, and installation status. The marketplace concept and its UI scope remain proposals awaiting confirmation.

## 7. Architecture decisions awaiting confirmation

The earlier discussion raised these decisions but did not record a user selection. The following are recommendations only:

| Decision | Proposed recommendation | Status |
|---|---|---|
| Agent tool discovery | Dynamically discover relevant tools for each task | Awaiting confirmation |
| Tool access model | Shared registry with agent-specific access profiles | Awaiting confirmation |
| Missing tool handling | Generate, test, then request approval before installation | Awaiting confirmation |
| Supported tool sources | Native tools, MCP tools, and agent-generated tools | Awaiting confirmation |

The proposed direction is a dynamically discovered, shared, centrally governed ecosystem. It should be treated as a planning recommendation until explicitly approved.

## 8. Planning notes

- Build the categories incrementally; implementing all 15 at once would be a substantial undertaking.
- Verify which capabilities already exist before scheduling work.
- Preserve the distinction between a tool being proposed, installed, available, and authorized for a particular task.
- Confirm the architecture choices in Section 7 before treating them as settled requirements.
