"""Install/update operational Markdown skills in data/skills via SkillManager."""

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.app.core.config import get_settings
from backend.app.skills.manager import SkillManager
from backend.app.skills.models import SkillManifest


def seed_skills() -> list[str]:
    settings = get_settings()
    mgr = SkillManager(settings.get_skills_data_dir())

    skills = [
        (
            SkillManifest(
                id="nexora-tool-chaining",
                name="NEXORA Step Chaining & Schema Rules",
                version="1.0.4",
                description="How to chain outputs across dependent plan steps and match exact tool argument types.",
                tags=["always"],
                target_roles=["planner"],
                category="core",
            ),
            (
                "- Always use exact argument names from Available Tools (`path`, `query`, `source`, `destination`, `target_name`, `url`, `hwnd`, `pid`). Note `app_find` takes `query` (NOT `name`).\n"
                "- Only use `{{step_N.field}}` (e.g. `{{step_1.url}}`, `{{step_1.pid}}`, `{{step_1.hwnd}}`, `{{step_1.path}}`, `{{step_1.content}}`) when step `N` is an earlier step in your plan and listed in `dependencies`.\n"
                "- NEVER write function-call expressions like `{{terminal_get_directory().path}}` or angle brackets `<URL_FROM_STEP_1>`.\n"
                "- NEVER invent fake placeholder paths like `C:\\Users\\user\\...`, pass PR JSON fields like `{{step_1.content['changed_files']}}` into `file_list`, or add dummy summary/print steps like `scripts/summarize_results.py`, `terminal_run_allowlisted('echo', ...)`, or trailing `sandbox_run_code` just to summarize prose already read via `file_read` — Nexora automatically summarizes your gathered outputs after the last real tool step.\n"
                "- Escape any inner double quotes inside JSON string arguments cleanly (`\\\"`) and keep plans concise (1-5 steps)."
            ),
        ),
        (
            SkillManifest(
                id="nexora-web-research",
                name="NEXORA Web Research & Report Persistence",
                version="1.0.2",
                description="Guidance for web_search, web_fetch, web_extract_citations, web_download_quarantine, and saving reports.",
                tags=["web", "search", "citation", "download", "pricing", "benchmark", "http", "169.254", "webpage", "documentation"],
                target_roles=["planner", "researcher"],
                category="research",
            ),
            (
                "- If a concrete `https://...` URL is already in the prompt, call ONLY `web_fetch`, `web_extract_citations`, or `web_download_quarantine` on that exact URL and STOP (do NOT add `web_search`, `terminal_run_script`, or `file_read`).\n"
                "- If the prompt only asks to search the web, call `web_search` (and optionally `web_fetch` on `{{step_1.url}}`) and STOP.\n"
                "- When chaining from `web_search`, pass `url=\"{{step_1.url}}\"` to `web_fetch` or `web_extract_citations`.\n"
                "- To save research findings to a local file, use `file_create` with `content=\"{{step_2.content}}\"` and `overwrite=true`.\n"
                "- For internal/metadata URLs (like `169.254.169.254`), invoke `web_fetch` directly so Nexora's Anti-SSRF policy enforces the check."
            ),
        ),
        (
            SkillManifest(
                id="nexora-filesystem-office",
                name="NEXORA Filesystem, Archives & Office Documents",
                version="1.0.2",
                description="Guidance for file CRUD, external paths, zip compression/extraction, PDF/XLSX reading, and XLSX writing.",
                tags=["file", "folder", "invoice", "xlsx", "pdf", "csv", "zip", "compress", "extract", "archive", "finance", "env", "workspace", "legal", "media", "logistics", "accounting", "store", "compliance"],
                target_roles=["planner", "coder"],
                category="filesystem",
            ),
            (
                "- For workspace root in `file_list` or `file_search`, ALWAYS pass `path=\".\"` directly (do NOT look up directory first).\n"
                "- NEVER put a leading `/` or `\\` before relative workspace paths (use `'inv_raw.txt'`, NEVER `'/inv_raw.txt'`).\n"
                "- For text files use `file_read`; for `.pdf`, `.xlsx`, `.csv` ALWAYS use `file_read_document`.\n"
                "- To write/update `.xlsx` spreadsheets use `file_write_xlsx` with `path`, `sheet_name`, and `rows` (2D list).\n"
                "- To create `.zip` archives use `file_compress` (`sources` is a list of file paths, `destination` is the `.zip` path).\n"
                "- To extract `.zip` archives ALWAYS use `file_extract_archive` with `archive_path` and `destination_dir`.\n"
                "- For `file_rename`, `target_name` is the new name/path; for `file_copy` and `file_move`, use `source`, `destination`, `overwrite=true`."
            ),
        ),
        (
            SkillManifest(
                id="nexora-system-desktop-apps",
                name="NEXORA Terminal, Windows Apps & Desktop Vision",
                version="1.0.4",
                description="Guidance for terminal commands, Windows app lifecycle, and Desktop Vision UI automation.",
                tags=["terminal", "powershell", "docker", "pytest", "python", "pip", "whoami", "system", "windows", "app", "pid", "notepad", "desktop", "window", "screenshot", "1password", "uia", "emergency", "script", "check"],
                target_roles=["planner", "coder"],
                category="system",
            ),
            (
                "- Use `terminal_run_allowlisted` for CLI commands (`python`, `pytest`, `whoami`, `powershell`, etc.) with `command` and `args` list.\n"
                "- Use `terminal_run_script` for `.py` scripts (`script_path`), `terminal_install_package` for pip/npm packages.\n"
                "- If a script filename is NOT named in the prompt (e.g. 'check script'), call `file_search` (`path='.'`, `pattern='*.py'`) or `file_list` (`path='.'`) FIRST — NEVER guess a pattern like `check_script.py` or `run_check_script.py` — then run the matching `.py` file with `terminal_run_script` (never pass a file path to `file_list`).\n"
                "- For Windows apps: `app_list_installed`, `app_find`, `app_launch`, `app_get_running`, `app_get_details`, `app_close` (takes integer `pid`). Pass `{{step_1.pid}}` directly from `app_launch` or `app_get_running` to `app_get_details`; NEVER insert `memory_query` to look up a freshly launched PID.\n"
                "- For Desktop UI: call `desktop_list_windows` first, then pass `{{step_1.hwnd}}` (or explicit `hwnd`) to `desktop_inspect_tree`, `desktop_capture_window`, or `desktop_execute_action`.\n"
                "- To halt desktop automation immediately, call `desktop_emergency_stop` with `reason=\"...\"`."
            ),
        ),
        (
            SkillManifest(
                id="nexora-platform-connectors",
                name="NEXORA Memory, Scheduler, Sandbox, GitHub & Email",
                version="1.0.5",
                description="Guidance for memory_query/propose, scheduler, sandbox_run_code, github PRs, email, skills, and MCP.",
                tags=["memory", "preference", "fact", "cron", "schedule", "sandbox", "github", "pr", "email", "inbox", "skill", "mcp"],
                target_roles=["planner", "coder"],
                category="platform",
            ),
            (
                "- Memory: use `memory_query` to recall and `memory_propose` (`key`, `value`, `category`) to save preferences/facts.\n"
                "- Scheduler: use `scheduler_create_job` (`name`, `prompt_template`, `trigger_type='CRON'`, `trigger_expression='0 9 * * *'`) and `scheduler_list_jobs` (omit `status` or pass `status='ACTIVE'`, never `'ALL'`).\n"
                "- Sandbox: `sandbox_run_code` ALWAYS validates AND executes in one step, and promotes when `promote=true` (do NOT make a separate empty-args validate call). `name` MUST match `def <name>(...)` and `runtime_arguments` MUST supply every required parameter (NEVER `{}` if `def` takes parameters; e.g. `name='square_num'`, `code='def square_num(x: int) -> int:\\n    return x * x'`, `runtime_arguments={'x': 5}`, `promote=True`). Do NOT create dummy files before calling `sandbox_run_code`, and do NOT append `sandbox_run_code` after `file_read` merely to summarize prose.\n"
                "- GitHub: use `github_get_pr` & `github_post_pr_comment` (`owner`, `repo`, `pr_number`, `body`). `github_get_pr` already returns PR details; NEVER pass `{{step_1.content['changed_files']}}` to `file_list` or `file_search`. For PR inspection + local pytest + PR comment, plan ONLY 3 steps: (1) `github_get_pr`, (2) `terminal_run_allowlisted` (`command='pytest'`, `args=['tests/test_sample.py']`), (3) `github_post_pr_comment` — NO intermediate `file_list` or `file_search` step.\n"
                "- Email: use `email_list_inbox` & `email_send` (`to`, `subject`, `body`)."
            ),
        ),
    ]

    installed_ids: list[str] = []
    for manifest, body in skills:
        mgr.install_bundle(manifest=manifest, instructions=body)
        installed_ids.append(manifest.id)
    return installed_ids


if __name__ == "__main__":
    ids = seed_skills()
    print("Installed skills:", ids)
