"""SEH command-line entrypoint."""
import argparse
import json
from pathlib import Path
import sys

from .inspection import inspect_project
from . import lifecycle, evidence, changes, workflow, maintenance, specifications


def find_root(start: Path) -> Path:
    for path in (start, *start.parents):
        if (path / "config/model.toml").is_file():
            return path
    raise ValueError("Cannot find config/model.toml; use --project-root PATH")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="seh", description="Capella/Arcadia inspection, bounded editing, audit workflows, and reporting")
    commands = parser.add_subparsers(dest="command", required=True)
    for command in ("connect-model", "model-status", "capture-model", "update-model"):
        sub = commands.add_parser(command)
        sub.add_argument("--project-root", type=Path)
        sub.add_argument("--json", action="store_true")
        if command == "connect-model":
            sub.add_argument("--project", required=True, type=Path)
            sub.add_argument("--workcopy", required=True)
        if command == "update-model":
            sub.add_argument("run_id")
    init = commands.add_parser("init-project", help="Create a named empty Capella project under work/")
    init.add_argument("destination", type=Path)
    init.add_argument("--name")
    init.add_argument("--capella", type=Path)
    init.add_argument("--project-root", type=Path)
    init.add_argument("--json", action="store_true")
    inspect = commands.add_parser("inspect", help="Verify and inventory the configured reference model")
    inspect.add_argument("--workcopy")
    inspect.add_argument("--project-root", type=Path, help="Repository root (otherwise discover from current directory)")
    inspect.add_argument("--json", action="store_true", help="Emit deterministic full inventory as JSON")
    for command in ("prepare-workcopy", "checkpoint", "restore", "diff", "verify-noop"):
        sub = commands.add_parser(command)
        sub.add_argument("name", help="Workcopy name under work/")
        if command in ("checkpoint", "restore"):
            sub.add_argument("destination", help="New destination name; existing directories are never overwritten")
        sub.add_argument("--project-root", type=Path)
        sub.add_argument("--json", action="store_true")
    for command in ("validate-records", "impact", "propose-change"):
        sub = commands.add_parser(command)
        sub.add_argument("--project-root", type=Path)
        sub.add_argument("--workcopy", help="Read current workcopy state instead of reference")
        sub.add_argument("--json", action="store_true")
        if command == "impact":
            sub.add_argument("model_id")
            sub.add_argument("--depth", type=int, default=1, choices=(1, 2, 3))
        else:
            sub.add_argument("--records", type=Path, required=True)
        if command == "validate-records":
            sub.add_argument("--proposal", type=Path)
        if command == "propose-change":
            for flag in ("requirement", "target", "name", "description", "id"):
                sub.add_argument("--" + flag, required=True)
    apply = commands.add_parser("apply-change", help="Apply a reviewed draft to a NEW experimental workcopy")
    apply.add_argument("--records", type=Path, required=True)
    apply.add_argument("--proposal", type=Path, required=True)
    apply.add_argument("--destination", required=True)
    apply.add_argument("--workcopy")
    apply.add_argument("--allow-draft", action="store_true")
    apply.add_argument("--project-root", type=Path)
    apply.add_argument("--json", action="store_true")
    restore = commands.add_parser("restore-change", help="Restore a pre-change checkpoint into a new workcopy")
    restore.add_argument("name")
    restore.add_argument("destination")
    restore.add_argument("--project-root", type=Path)
    restore.add_argument("--json", action="store_true")
    run = commands.add_parser("run-workflow", help="Record a repeatable proposal-review/application workflow")
    run.add_argument("name")
    for flag in ("request", "records", "proposal"):
        run.add_argument("--" + flag, required=True)
    for flag in ("destination", "workcopy", "provider", "model"):
        run.add_argument("--" + flag)
    run.add_argument("--allow-draft", action="store_true")
    run.add_argument("--capella", type=Path, help="Compare the saved output with its checkpoint using capellac")
    run.add_argument("--update-current", action="store_true",
                     help="Install the native-validated result in the connected, closed workspace")
    run.add_argument("--open-session", action="store_true", help="Use the SEH Sirius session extension for validation")
    run.add_argument("--project-root", type=Path)
    run.add_argument("--json", action="store_true")
    for command in ("review-run", "show-run"):
        sub = commands.add_parser(command)
        sub.add_argument("name")
        sub.add_argument("--project-root", type=Path)
        sub.add_argument("--json", action="store_true")
        if command == "review-run":
            sub.add_argument("--reviewer", required=True)
            sub.add_argument("--outcome", required=True, choices=("approved_experiment", "changes_requested", "rejected", "accepted_baseline"))
            sub.add_argument("--rationale", required=True)
            sub.add_argument("--native-report")
            sub.add_argument("--sign-key", type=Path, help="Optional OpenSSH private key to detach-sign the review event")
    for command in ("audit-workcopy", "rebase-proposal", "exercise-maintenance"):
        sub = commands.add_parser(command)
        sub.add_argument("name")
        sub.add_argument("--records", type=Path, required=True)
        sub.add_argument("--project-root", type=Path)
        sub.add_argument("--json", action="store_true")
        if command != "exercise-maintenance":
            sub.add_argument("--proposal", type=Path, required=command == "rebase-proposal")
        if command == "rebase-proposal":
            sub.add_argument("--id", required=True)
        if command == "exercise-maintenance":
            sub.add_argument("--destination-prefix", required=True)
    for command in ("generate-spec", "trade-study"):
        sub = commands.add_parser(command)
        sub.add_argument("--records", type=Path, required=True)
        sub.add_argument("--study", type=Path, required=command == "trade-study")
        sub.add_argument("--workcopy")
        sub.add_argument("--project-root", type=Path)
        sub.add_argument("--json", action="store_true")
        if command == "generate-spec":
            sub.add_argument("--output", type=Path, required=True)
    reports = commands.add_parser("generate-reports", help="Generate source-bound draft SSS and SSDD documents")
    reports.add_argument("--profile", type=Path, required=True)
    reports.add_argument("--output", type=Path, required=True)
    reports.add_argument("--workcopy")
    reports.add_argument("--records", type=Path)
    reports.add_argument("--formats", help="Explicit comma-separated formats: md,json,docx,pdf")
    reports.add_argument("--project-root", type=Path)
    reports.add_argument("--json", action="store_true")
    for command, help_text in (
        ("capture-need", "Record a verbatim stakeholder need and optional draft requirement"),
        ("plan-diagrams", "Freeze an additive native diagram proposal for review"),
        ("plan-layer", "Freeze a single-layer draft for review without applying it"),
        ("explore", "Build offline architecture views and a trace gap report"),
        ("serve", "Open the local review and proposal workbench"),
    ):
        sub = commands.add_parser(command, help=help_text)
        sub.add_argument("--project-root", type=Path)
        sub.add_argument("--records", type=Path, help="Evidence JSON (defaults to linked evidence on a guided workcopy)")
        sub.add_argument("--workcopy")
        if command != "serve":
            sub.add_argument("--json", action="store_true")
        if command == "capture-need":
            for field in ("id", "statement", "locator", "output"):
                sub.add_argument("--" + field, required=True)
            sub.add_argument("--kind", choices=("user_statement", "document"), default="user_statement")
            sub.add_argument("--requirement", help="Proposed requirement text")
            sub.add_argument("--criterion", action="append", help="Repeat for each proposed acceptance criterion")
        elif command == "plan-diagrams":
            sub.add_argument("run_id")
            sub.add_argument("--spec", type=Path, required=True)
            sub.add_argument("--request", required=True)
            sub.add_argument("--extend", action="store_true", help="Use existing descriptor IDs from the diagram workcopy")
        elif command == "plan-layer":
            sub.add_argument("run_id")
            sub.add_argument("--layer", choices=("OA", "SA", "LA", "PA"), required=True)
            for field in ("request", "requirement", "parent", "name", "description"):
                sub.add_argument("--" + field, required=True)
            sub.add_argument("--owner", help="Existing entity/component UUID for allocation")
            sub.add_argument("--create-owner", help="Name of a proposed entity/component to create and allocate")
            sub.add_argument("--owner-parent", help="Existing component or package UUID for --create-owner")
            sub.add_argument("--actor", action="store_true", help="Create an actor with --create-owner")
            sub.add_argument("--realizes", help="Explicit preceding-layer function UUID (required after OA)")
        else:
            if command == "serve":
                sub.add_argument("--port", type=int, default=8765)
                sub.add_argument("--no-browser", action="store_true")
            else:
                sub.add_argument("--output", type=Path, required=True, help="New directory under reports/")
                sub.add_argument("--strict", action="store_true", help="Return failure after publication if structural gaps remain")
                sub.add_argument("--require-verified", action="store_true", help="Fail unless all active criteria have passing results")
                sub.add_argument("--require-within-budget", action="store_true", help="Fail after publishing if any budget is exceeded or unknown")
            sub.add_argument("--results", type=Path, action="append", default=[], help="Repeat for each revision-bound test result")
            sub.add_argument("--trade-offs", type=Path, help="Variant options and stakeholder preferences for --budgets")
            sub.add_argument("--budgets", type=Path, help="Engineering budget study for --variants (or standalone v2)")
            sub.add_argument("--resources", type=Path, help="Graph-bound HW/SW co-design resource study JSON")
            sub.add_argument("--mapping", type=Path, help="Opt-in cross-boundary federated budget mapping JSON")
            sub.add_argument("--impact-element", help="Optional element ID to run bidirectional federated impact analysis")
            sub.add_argument("--deployment",action="store_true",help="Verify the deployed workcopy against its frozen host plan")
            sub.add_argument("--variants", type=Path, help="Revision-bound product family manifest")
            sub.add_argument("--native-report", type=Path, help="Current native comparison for this workcopy")
            sub.add_argument("--compare-workcopy", help="Include a side-by-side semantic diff against an earlier workcopy")
            sub.add_argument("--compare-reference", action="store_true", help="Include a side-by-side semantic diff against the reference model")
    sub = commands.add_parser("record-test", help="Bind a supplied test observation to an exact acceptance criterion")
    sub.add_argument("--project-root", type=Path)
    sub.add_argument("--records", type=Path)
    sub.add_argument("--workcopy")
    sub.add_argument("--json", action="store_true")
    sub.add_argument("--scenario", help="Optional native scenario UUID")
    for field in ("requirement","criterion-id","test-id","method","observed","artifact","executed-at","model-digest","evidence-digest","output"):
        sub.add_argument("--" + field, required=True)
    sub.add_argument("--status", required=True, choices=("passed","failed","blocked","inconclusive"))
    for command in ("native-compare", "compare-findings"):
        sub = commands.add_parser(command, help="Compare isolated Capella runs" if command == "native-compare" else "Compare two archived Capella HTML reports")
        sub.add_argument("--project-root", type=Path)
        sub.add_argument("--output", type=Path, required=True)
        sub.add_argument("--json", action="store_true")
        if command == "native-compare":
            sub.add_argument("--workcopy", required=True)
            sub.add_argument("--capella", type=Path, required=True)
            sub.add_argument("--open-session", action="store_true", help="Use the SEH Sirius session extension for validation")
        else:
            sub.add_argument("--before", type=Path, required=True)
            sub.add_argument("--after", type=Path, required=True)
    sub = commands.add_parser("plan-deployment",help="Plan deployment of the selected product on its physical host")
    sub.add_argument("run_id")
    sub.add_argument("--workcopy",required=True)
    sub.add_argument("--host-run",required=True)
    sub.add_argument("--project-root",type=Path)
    sub.add_argument("--json",action="store_true")
    sub = commands.add_parser("plan-decision", help="Freeze an eligible product choice and propose a physical host")
    sub.add_argument("run_id")
    sub.add_argument("--project-root",type=Path)
    sub.add_argument("--workcopy",required=True)
    sub.add_argument("--records",type=Path)
    sub.add_argument("--json",action="store_true")
    for flag in ("selection","variants","budgets","trade-offs"):
        sub.add_argument("--"+flag,type=Path,required=True)
    sub = commands.add_parser("plan-refactor", help="Audit a bounded function rename or leaf split without applying it")
    sub.add_argument("run_id")
    sub.add_argument("--action", choices=("rename_function", "split_leaf"), required=True)
    sub.add_argument("--project-root", type=Path)
    sub.add_argument("--records", type=Path)
    sub.add_argument("--workcopy")
    sub.add_argument("--json", action="store_true")
    for field in ("target", "requirement", "request", "name", "rationale"):
        sub.add_argument("--" + field, required=True)
    sub.add_argument("--second-name")
    for field in ("first-port", "second-port"):
        sub.add_argument("--" + field, action="append", default=[])
    exp_reqif = commands.add_parser("export-reqif", help="Export validated SEH records to OMG ReqIF 1.2 XML")
    exp_reqif.add_argument("--records", type=Path, required=True)
    exp_reqif.add_argument("--output", type=Path, required=True)
    exp_reqif.add_argument("--title", default="SEH Engineering Evidence")
    exp_reqif.add_argument("--project-root", type=Path)
    exp_reqif.add_argument("--json", action="store_true")
    imp_reqif = commands.add_parser("import-reqif", help="Import OMG ReqIF 1.2 XML into draft SEH records JSON")
    imp_reqif.add_argument("--input", type=Path, required=True)
    imp_reqif.add_argument("--output", type=Path, required=True)
    imp_reqif.add_argument("--merge-into", type=Path)
    imp_reqif.add_argument("--locator-prefix")
    imp_reqif.add_argument("--project-root", type=Path)
    imp_reqif.add_argument("--json", action="store_true")
    gen_icd = commands.add_parser("generate-icd", help="Generate automated Interface Control Document (ICD) artifacts under reports/")
    gen_icd.add_argument("--output", type=Path, required=True)
    gen_icd.add_argument("--workcopy")
    gen_icd.add_argument("--records", type=Path)
    gen_icd.add_argument("--project-root", type=Path)
    gen_icd.add_argument("--json", action="store_true")
    init_chain_cmd = commands.add_parser("init-audit-chain", help="Initialize hash-chained runs/audit-chain.jsonl from existing runs")
    init_chain_cmd.add_argument("--project-root", type=Path)
    init_chain_cmd.add_argument("--json", action="store_true")
    ver_chain_cmd = commands.add_parser("verify-audit-chain", help="Verify tamper-evident hash chain and optional OpenSSH review signatures")
    ver_chain_cmd.add_argument("--allowed-signers", type=Path)
    ver_chain_cmd.add_argument("--require-signatures", action="store_true")
    ver_chain_cmd.add_argument("--project-root", type=Path)
    ver_chain_cmd.add_argument("--json", action="store_true")
    ver_sig_cmd = commands.add_parser("verify-signature", help="Verify a detached OpenSSH SSHSIG signature against allowed_signers")
    ver_sig_cmd.add_argument("--payload", type=Path, required=True)
    ver_sig_cmd.add_argument("--signature", type=Path, required=True)
    ver_sig_cmd.add_argument("--allowed-signers", type=Path, required=True)
    ver_sig_cmd.add_argument("--principal")
    ver_sig_cmd.add_argument("--project-root", type=Path)
    ver_sig_cmd.add_argument("--json", action="store_true")
    promote_cmd = commands.add_parser("promote-baseline", help="Create an immutable, hash-bound baseline promotion manifest for an accepted run")
    promote_cmd.add_argument("run_id")
    promote_cmd.add_argument("--reviewer", required=True)
    promote_cmd.add_argument("--rationale", required=True)
    promote_cmd.add_argument("--output", type=Path, required=True)
    promote_cmd.add_argument("--sign-key", type=Path)
    promote_cmd.add_argument("--project-root", type=Path)
    promote_cmd.add_argument("--json", action="store_true")
    pr_comment_cmd = commands.add_parser("format-native-pr-comment", help="Format a native_comparison JSON report as a GitHub PR Markdown table")
    pr_comment_cmd.add_argument("--comparison", type=Path, required=True)
    pr_comment_cmd.add_argument("--output", type=Path)
    pr_comment_cmd.add_argument("--title", default="Native Capella 7.1.0 Validation Delta")
    pr_comment_cmd.add_argument("--project-root", type=Path)
    pr_comment_cmd.add_argument("--json", action="store_true")
    lint_cmd = commands.add_parser("lint", help="Run automated Arcadia architecture quality rules and compute a 0-100 Health Scorecard")
    lint_cmd.add_argument("--workcopy")
    lint_cmd.add_argument("--records", type=Path)
    lint_cmd.add_argument("--fail-on", choices=("none", "error", "warning"), default="error")
    lint_cmd.add_argument("--min-score", type=int)
    lint_cmd.add_argument("--hotspot-threshold", type=int, default=8)
    lint_cmd.add_argument("--disable", action="append", default=[], help="Disable a lint rule code (repeatable, e.g. --disable ARC-009)")
    lint_cmd.add_argument("--format", choices=("text", "json", "markdown", "sarif"), default="text")
    lint_cmd.add_argument("--output", type=Path)
    lint_cmd.add_argument("--project-root", type=Path)
    lint_cmd.add_argument("--json", action="store_true")
    vt_cmd = commands.add_parser("variant-trade", help="Run constraint-aware variant trade study with Pareto analysis and deterministic sensitivity sweeps")
    vt_cmd.add_argument("--budgets", type=Path, required=True, help="Parametric budget study JSON (v1 or v2)")
    vt_cmd.add_argument("--trade-offs", type=Path, required=True, help="Variant trade-off options JSON (v1 or v2)")
    vt_cmd.add_argument("--variants", type=Path, help="Product family manifest JSON (required for v1, optional for standalone v2)")
    vt_cmd.add_argument("--records", type=Path, help="Evidence records JSON (required with --variants)")
    vt_cmd.add_argument("--resources", type=Path, help="Optional Capella PA resource study JSON for federated scoping")
    vt_cmd.add_argument("--mapping", type=Path, help="Optional cross-boundary SysML v2 -> Capella mapping JSON")
    vt_cmd.add_argument("--sweeps", type=Path, help="Optional JSON file containing sensitivity sweep definitions")
    vt_cmd.add_argument("--workcopy")
    vt_cmd.add_argument("--output", type=Path, help="Optional output directory for trade-report.json and trade-report.md")
    vt_cmd.add_argument("--project-root", type=Path)
    vt_cmd.add_argument("--json", action="store_true")
    cd_cmd = commands.add_parser("codesign", help="Run graph-bound HW/SW co-design rollups (node load, link bandwidth, latency chains)")
    cd_cmd.add_argument("--study", type=Path, required=True, help="Resource study JSON bound to Capella PA UUIDs")
    cd_cmd.add_argument("--mapping", type=Path, help="Optional cross-boundary SysML v2 -> Capella budget mapping JSON")
    cd_cmd.add_argument("--budget", type=Path, help="Optional parametric v2 budget JSON for reconciliation with --mapping")
    cd_cmd.add_argument("--records", type=Path, help="Optional evidence JSON bound into federated analysis_digest")
    cd_cmd.add_argument("--variants", type=Path, help="Optional variants JSON bound into federated analysis_digest")
    cd_cmd.add_argument("--workcopy")
    cd_cmd.add_argument("--fail-on", choices=("none", "error", "warning"), default="error")
    cd_cmd.add_argument("--format", choices=("text", "json", "markdown"), default="text")
    cd_cmd.add_argument("--output", type=Path)
    cd_cmd.add_argument("--project-root", type=Path)
    cd_cmd.add_argument("--json", action="store_true")
    fi_cmd = commands.add_parser("federated-impact", help="Trace bidirectional cross-model change impact, witness paths, and affected variants")
    fi_cmd.add_argument("element", help="Changed Capella UUID or SysML v2 element ID")
    fi_cmd.add_argument("--study", type=Path, help="Resource study JSON for cross-boundary budget impact")
    fi_cmd.add_argument("--mapping", type=Path, help="Cross-boundary budget mapping JSON")
    fi_cmd.add_argument("--records", type=Path, help="Evidence JSON for requirement and criterion impact")
    fi_cmd.add_argument("--variants", type=Path, help="Product variants JSON for affected/unaffected variant breakdown")
    fi_cmd.add_argument("--budget", type=Path, help="Optional parametric v2 budget JSON for reconciliation")
    fi_cmd.add_argument("--depth", type=int, default=6)
    fi_cmd.add_argument("--workcopy")
    fi_cmd.add_argument("--project-root", type=Path)
    fi_cmd.add_argument("--json", action="store_true")
    alt_cmd = commands.add_parser("compare-alternatives", help="Simulate and compare 2+ candidate proposals in ephemeral workspaces")
    alt_cmd.add_argument("--records", type=Path, required=True)
    alt_cmd.add_argument("--proposal", action="append", required=True, help="Repeat as LABEL=PATH or PATH for each candidate proposal (min 2)")
    alt_cmd.add_argument("--workcopy")
    alt_cmd.add_argument("--resources", type=Path, help="Optional HW/SW co-design resource study JSON")
    alt_cmd.add_argument("--allow-draft", action="store_true", default=True)
    alt_cmd.add_argument("--format", choices=("text", "json", "markdown"), default="text")
    alt_cmd.add_argument("--output", type=Path)
    alt_cmd.add_argument("--project-root", type=Path)
    alt_cmd.add_argument("--json", action="store_true")
    be_cmd = commands.add_parser("backends", help="List registered SEH model backends and capabilities (Capella, SysML v2)")
    be_cmd.add_argument("--json", action="store_true")
    lsp_cmd = commands.add_parser("lsp", help="Start the zero-dependency SysML v2 Language Server (LSP 3.17 over stdio)")
    lsp_cmd.add_argument("--project-root", type=Path)
    syson_ls = commands.add_parser("syson-projects", help="List projects on an Eclipse SysON / OMG Systems Modeling API v2 server")
    syson_ls.add_argument("--url", required=True, help="Base URL of the SysON / OMG REST server")
    syson_ls.add_argument("--token", help="Optional Bearer token (defaults to SEH_SYSON_TOKEN env var)")
    syson_ls.add_argument("--json", action="store_true")
    syson_pull = commands.add_parser("syson-pull", help="Pull a remote Eclipse SysON commit into a new isolated SEH workcopy")
    syson_pull.add_argument("--url", required=True)
    syson_pull.add_argument("--project-id", required=True)
    syson_pull.add_argument("--destination", required=True)
    syson_pull.add_argument("--commit-id")
    syson_pull.add_argument("--branch-id")
    syson_pull.add_argument("--filename", default="model.sysml")
    syson_pull.add_argument("--token")
    syson_pull.add_argument("--project-root", type=Path)
    syson_pull.add_argument("--json", action="store_true")
    syson_diff = commands.add_parser("syson-diff", help="Compare local SysML v2 model against a remote Eclipse SysON commit")
    syson_diff.add_argument("--url", required=True)
    syson_diff.add_argument("--project-id", required=True)
    syson_diff.add_argument("--commit-id")
    syson_diff.add_argument("--branch-id")
    syson_diff.add_argument("--workcopy")
    syson_diff.add_argument("--token")
    syson_diff.add_argument("--project-root", type=Path)
    syson_diff.add_argument("--json", action="store_true")
    syson_push = commands.add_parser("syson-push", help="Capability-gated push of a validated SysML v2 workcopy to a remote server")
    syson_push.add_argument("--url", required=True)
    syson_push.add_argument("--project-id", required=True)
    syson_push.add_argument("--workcopy", required=True)
    syson_push.add_argument("--base-commit-id", required=True, help="Expected remote head commit ID before pushing")
    syson_push.add_argument("--confirm-remote-write", action="store_true", help="Explicit opt-in required to mutate a remote server")
    syson_push.add_argument("--message", default="SEH audited SysML v2 commit")
    syson_push.add_argument("--token")
    syson_push.add_argument("--project-root", type=Path)
    syson_push.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    if args.command == "backends":
        from .backends import list_backends

        data = {"backends": list_backends()}
        if args.json:
            print(json.dumps(data, indent=2, ensure_ascii=True, sort_keys=True))
        else:
            for name, info in data["backends"].items():
                caps = ", ".join(k for k, v in info["capabilities"].items() if v)
                print(f"{name}: {caps}")
        return 0
    if args.command == "lsp":
        from .backends.sysmlv2.lsp import serve_stdio

        return serve_stdio(root=args.project_root.resolve() if args.project_root else None)
    if args.command == "syson-projects":
        from .backends.sysmlv2.syson import SysONClient

        try:
            projects = SysONClient(args.url, token=args.token).list_projects()
        except Exception as error:
            print(f"seh: {type(error).__name__}: {error}", file=sys.stderr)
            return 1
        print(json.dumps({"server_url": args.url, "projects": projects}, indent=2, ensure_ascii=True, sort_keys=True))
        return 0
    try:
        root = args.project_root.resolve() if args.project_root else find_root(Path.cwd())
        from . import live
        if (args.command != "connect-model" and hasattr(args, "workcopy")
                and args.workcopy in (None, "current") and (root / live.CONFIG).exists()):
            args.workcopy = live.current(root)
        if args.command == "serve":
            from .workbench import serve
            serve(root, args)
            return 0
        if args.command == "connect-model":
            report = live.capture(root, args.project, args.workcopy)
        elif args.command == "model-status":
            report = live.status(root)
        elif args.command == "capture-model":
            report = live.capture(root)
        elif args.command == "update-model":
            report = live.update(root, args.run_id)
        elif args.command == "init-project":
            from . import seed
            name = args.name if args.name is not None else input("Project name: ")
            report = seed.initialize(root, args.destination, name, args.capella)
        elif args.command == "record-test":
            from . import verification
            report = verification.record(root, args)
        elif args.command == "plan-deployment":
            from . import deployment
            report = deployment.plan(root,args)
        elif args.command == "plan-decision":
            from . import decisions
            report = decisions.plan(root,args)
        elif args.command == "plan-diagrams":
            from . import diagrams
            report = diagrams.plan(root, args)
        elif args.command == "plan-refactor":
            from . import refactor
            report = refactor.plan(root, args)
        elif args.command == "export-reqif":
            from . import reqif
            from .inspection import inside
            records = json.loads(inside(root, args.records).read_text(encoding="utf-8-sig"))
            report = reqif.export_reqif(records, inside(root, args.output), title=args.title)
        elif args.command == "import-reqif":
            from . import reqif
            from .inspection import inside
            merge_path = inside(root, args.merge_into) if args.merge_into else None
            report = reqif.import_reqif(
                inside(root, args.input),
                inside(root, args.output),
                merge_into=merge_path,
                locator_prefix=args.locator_prefix,
            )
        elif args.command == "generate-icd":
            from . import icd
            report = icd.generate(root, args.output, workcopy=args.workcopy, records_path=args.records)
        elif args.command == "init-audit-chain":
            from . import provenance
            report = provenance.init_chain(root)
        elif args.command == "verify-audit-chain":
            from . import provenance
            allowed = args.allowed_signers.resolve() if args.allowed_signers else None
            report = provenance.verify_chain(root, allowed_signers=allowed, require_signatures_for_reviews=args.require_signatures)
        elif args.command == "verify-signature":
            from . import provenance
            report = provenance.verify_signature(args.payload.resolve(), args.signature.resolve(), args.allowed_signers.resolve(), principal=args.principal)
        elif args.command == "promote-baseline":
            from . import provenance
            report = provenance.promote_baseline(
                root,
                args.run_id,
                args.output,
                reviewer=args.reviewer,
                rationale=args.rationale,
                sign_key=args.sign_key.resolve() if args.sign_key else None,
            )
        elif args.command == "compare-alternatives":
            from . import alternatives
            from .inspection import inside
            parsed: list[tuple[str, Path]] = []
            for raw in args.proposal:
                if "=" in raw:
                    lbl, pstr = raw.split("=", 1)
                    parsed.append((lbl.strip(), Path(pstr.strip())))
                else:
                    p = Path(raw.strip())
                    parsed.append((p.stem, p))
            report = alternatives.compare_alternatives(
                root,
                records_path=args.records,
                proposals=parsed,
                workcopy=args.workcopy,
                resources_path=args.resources,
                allow_draft=args.allow_draft,
            )
            fmt = "json" if args.json else args.format
            if fmt == "markdown":
                rendered = alternatives.format_markdown(report)
            elif fmt == "json":
                rendered = json.dumps(report, indent=2, ensure_ascii=True, sort_keys=True)
            else:
                rendered = alternatives.format_text(report)
            if args.output:
                out_path = inside(root, str(args.output))
                out_path.parent.mkdir(parents=True, exist_ok=True)
                out_path.write_text(rendered + ("" if rendered.endswith("\n") else "\n"), encoding="utf-8")
                if fmt == "json":
                    print(json.dumps({**report, "output": out_path.relative_to(root).as_posix()}, indent=2, ensure_ascii=True, sort_keys=True))
                else:
                    print(alternatives.format_text(report))
                    print(f"Wrote {fmt} report: {out_path.relative_to(root).as_posix()}")
            else:
                print(rendered)
            return 1 if report.get("passed") is False else 0
        elif args.command == "variant-trade":
            from . import budgets as budgets_mod
            from . import federation_budgets as fed_budgets_mod
            from . import guided as guided_mod
            from . import trades as trades_mod
            from . import variants as variants_mod
            from .inspection import inside

            budget_spec = json.loads(inside(root, str(args.budgets)).read_text(encoding="utf-8-sig"))
            trade_spec = json.loads(inside(root, str(args.trade_offs)).read_text(encoding="utf-8-sig"))
            extra_sweeps = (
                json.loads(inside(root, str(args.sweeps)).read_text(encoding="utf-8-sig"))
                if args.sweeps
                else None
            )
            if isinstance(extra_sweeps, dict):
                extra_sweeps = extra_sweeps.get("sweeps")
            if args.variants:
                from . import architecture as arch_mod
                from . import verification as ver_mod

                records = guided_mod.read_records(root, args.records, args.workcopy)
                ctx = evidence.model_context(root, args.workcopy)
                arch_data = arch_mod.build(ctx, records)
                arch_data["verification"] = ver_mod.matrix(records, [])
                var_spec = json.loads(inside(root, str(args.variants)).read_text(encoding="utf-8-sig"))
                family = variants_mod.compile_family(var_spec, arch_data)
            else:
                ctx = evidence.model_context(root, args.workcopy)
                ev_dig = evidence.digest(guided_mod.read_records(root, args.records, args.workcopy)) if args.records else "standalone"
                family = budgets_mod.standalone_family(budget_spec, ctx["base_digest"], ev_dig)
            budget_report = budgets_mod.evaluate(budget_spec, family)
            fed_report = None
            if args.mapping:
                if not args.resources:
                    raise ValueError("--mapping requires --resources")
                fed_report = fed_budgets_mod.evaluate_federated_project(
                    root,
                    args.resources,
                    args.mapping,
                    workcopy=args.workcopy,
                    records_path=args.records,
                    budget_path=args.budgets,
                    variants_path=args.variants,
                )
            report = trades_mod.evaluate(
                trade_spec,
                family,
                budget_report,
                federated_report=fed_report,
                sweeps=extra_sweeps,
            )
            if args.output:
                out_dir = inside(root, str(args.output))
                out_dir.mkdir(parents=True, exist_ok=True)
                (out_dir / "trade-report.json").write_text(
                    json.dumps(report, indent=2, ensure_ascii=True, sort_keys=True) + "\n", encoding="utf-8"
                )
                (out_dir / "trade-report.md").write_text(trades_mod.format_markdown(report), encoding="utf-8")
        elif args.command == "codesign":
            from . import codesign, federation_budgets
            from .inspection import inside
            if args.mapping:
                report = federation_budgets.evaluate_federated_project(
                    root,
                    args.study,
                    args.mapping,
                    workcopy=args.workcopy,
                    records_path=args.records,
                    budget_path=args.budget,
                    variants_path=args.variants,
                    fail_on=args.fail_on,
                )
                fmt = "json" if args.json else args.format
                if fmt == "markdown":
                    rendered = federation_budgets.format_markdown(report)
                elif fmt == "json":
                    rendered = json.dumps(report, indent=2, ensure_ascii=True, sort_keys=True)
                else:
                    rendered = federation_budgets.format_text(report)
            else:
                report = codesign.evaluate_project(
                    root,
                    args.study,
                    workcopy=args.workcopy,
                    fail_on=args.fail_on,
                )
                fmt = "json" if args.json else args.format
                if fmt == "markdown":
                    rendered = codesign.format_markdown(report)
                elif fmt == "json":
                    rendered = json.dumps(report, indent=2, ensure_ascii=True, sort_keys=True)
                else:
                    rendered = codesign.format_text(report)
            if args.output:
                out_path = inside(root, str(args.output))
                out_path.parent.mkdir(parents=True, exist_ok=True)
                out_path.write_text(rendered + ("" if rendered.endswith("\n") else "\n"), encoding="utf-8")
                if fmt == "json":
                    print(json.dumps({**report, "output": out_path.relative_to(root).as_posix()}, indent=2, ensure_ascii=True, sort_keys=True))
                else:
                    print(federation_budgets.format_text(report) if args.mapping else codesign.format_text(report))
                    print(f"Wrote {fmt} report: {out_path.relative_to(root).as_posix()}")
            else:
                print(rendered)
            return 1 if report.get("passed") is False else 0
        elif args.command == "federated-impact":
            from . import federation_impact
            report = federation_impact.analyze_federated_impact(
                root,
                args.element,
                workcopy=args.workcopy,
                study_path=args.study,
                mapping_path=args.mapping,
                records_path=args.records,
                variants_path=args.variants,
                budget_path=args.budget,
                max_depth=args.depth,
            )
        elif args.command == "lint":
            from . import linter
            from .inspection import inside
            report = linter.lint_project(
                root,
                workcopy=args.workcopy,
                records_path=args.records,
                disabled_rules=set(args.disable),
                hotspot_threshold=args.hotspot_threshold,
                fail_on=args.fail_on,
                min_score=args.min_score,
            )
            fmt = "json" if args.json else args.format
            if fmt == "sarif":
                rendered = json.dumps(linter.format_sarif(report), indent=2, ensure_ascii=True)
            elif fmt == "markdown":
                rendered = linter.format_markdown(report)
            elif fmt == "json":
                rendered = json.dumps(report, indent=2, ensure_ascii=True, sort_keys=True)
            else:
                rendered = linter.format_text(report)
            if args.output:
                out_path = inside(root, str(args.output))
                out_path.parent.mkdir(parents=True, exist_ok=True)
                out_path.write_text(rendered + ("" if rendered.endswith("\n") else "\n"), encoding="utf-8")
                if fmt == "json":
                    print(json.dumps({**report, "output": out_path.relative_to(root).as_posix()}, indent=2, ensure_ascii=True, sort_keys=True))
                else:
                    print(linter.format_text(report))
                    print(f"Wrote {fmt} report: {out_path.relative_to(root).as_posix()}")
            else:
                print(rendered)
            return 1 if report.get("passed") is False else 0
        elif args.command == "format-native-pr-comment":
            from . import provenance
            from .inspection import inside
            comp_path = inside(root, str(args.comparison)) if not args.comparison.is_absolute() else args.comparison.resolve()
            md = provenance.format_native_pr_comment(json.loads(comp_path.read_text(encoding="utf-8")), title=args.title)
            if args.output:
                out_path = inside(root, str(args.output))
                out_path.parent.mkdir(parents=True, exist_ok=True)
                out_path.write_text(md, encoding="utf-8")
                report = {"passed": True, "output": out_path.relative_to(root).as_posix()}
            else:
                report = {"passed": True, "markdown": md}
        elif args.command in ("native-compare", "compare-findings"):
            from . import native
            if args.command == "native-compare":
                report = native.generate(root, args.output, workcopy=args.workcopy, capella=args.capella, open_session=args.open_session)
            else:
                report = native.generate(root, args.output, before=args.before, after=args.after)
        elif args.command in ("capture-need", "plan-layer", "explore"):
            from . import guided, explorer
            report = {"capture-need": guided.capture, "plan-layer": guided.plan, "explore": explorer.generate}[args.command](root, args)
        elif args.command == "generate-reports":
            from .reporting import generate
            report = generate(root, args.profile, root / args.output, args.workcopy, args.records,
                              args.formats.split(",") if args.formats is not None else None)
        elif args.command in ("generate-spec", "trade-study"):
            records = json.loads((root / args.records).read_text(encoding="utf-8-sig"))
            study = json.loads((root / args.study).read_text(encoding="utf-8-sig")) if args.study else None
            if args.command == "generate-spec":
                report = specifications.generate(root, records, root / args.output, args.workcopy, study)
            else:
                report = specifications.trade_study(study, records, evidence.model_context(root, args.workcopy))
        elif args.command in ("audit-workcopy", "rebase-proposal", "exercise-maintenance"):
            records = json.loads((root / args.records).read_text(encoding="utf-8-sig"))
            proposal = json.loads((root / args.proposal).read_text(encoding="utf-8-sig")) if getattr(args, "proposal", None) else None
            if args.command == "audit-workcopy":
                report = maintenance.audit(root, args.name, records, proposal)
            elif args.command == "rebase-proposal":
                report = maintenance.rebase(root, args.name, records, proposal, args.id)
            else:
                report = maintenance.exercise(root, args.name, args.destination_prefix, records)
        elif args.command == "run-workflow":
            if args.update_current:
                if not args.capella or args.workcopy != live.current(root):
                    raise ValueError("--update-current requires --capella and the connected model")
                args.destination = args.destination or args.name
            records = json.loads((root / args.records).read_text(encoding="utf-8-sig"))
            proposal = json.loads((root / args.proposal).read_text(encoding="utf-8-sig"))
            report = workflow.run(root, args.name, args.request, records, proposal, args.destination, args.workcopy, args.allow_draft, args.provider, args.model, args.capella, open_session=args.open_session)
            if args.update_current and report["passed"]:
                report["working_model"] = live.update(root, args.name)
        elif args.command == "review-run":
            report = workflow.review(root, args.name, args.reviewer, args.outcome, args.rationale, args.native_report, sign_key=args.sign_key)
        elif args.command == "show-run":
            report = workflow.show(root, args.name)
        elif args.command == "apply-change":
            records = json.loads((root / args.records).read_text(encoding="utf-8-sig"))
            proposal = json.loads((root / args.proposal).read_text(encoding="utf-8-sig"))
            report = changes.apply_change(root, records, proposal, args.destination, args.workcopy, args.allow_draft)
        elif args.command == "restore-change":
            report = changes.restore_change(root, args.name, args.destination)
        elif args.command == "syson-pull":
            from .backends.sysmlv2.syson import SysONClient, pull_to_workcopy

            client = SysONClient(args.url, token=args.token)
            report = pull_to_workcopy(
                root,
                client,
                args.project_id,
                args.destination,
                commit_id=args.commit_id,
                branch_id=args.branch_id,
                filename=args.filename,
            )
        elif args.command == "syson-diff":
            from .backends.sysmlv2.syson import SysONClient, compare_with_remote

            client = SysONClient(args.url, token=args.token)
            report = compare_with_remote(
                root,
                client,
                args.project_id,
                workcopy=args.workcopy,
                commit_id=args.commit_id,
                branch_id=args.branch_id,
            )
        elif args.command == "syson-push":
            from .backends.sysmlv2.syson import SysONClient, push_workcopy

            client = SysONClient(args.url, token=args.token)
            report = push_workcopy(
                root,
                client,
                args.project_id,
                args.workcopy,
                message=args.message,
                expected_base_commit_id=args.base_commit_id,
                confirm_remote_write=args.confirm_remote_write,
            )
        elif args.command == "inspect":
            report = inspect_project(root, args.workcopy)
        elif args.command in ("validate-records", "impact", "propose-change"):
            context = evidence.model_context(root, args.workcopy)
            if args.command == "impact":
                report = evidence.impact(context, args.model_id, args.depth)
            else:
                records = json.loads((root / args.records).read_text(encoding="utf-8-sig"))
                if args.command == "validate-records":
                    if args.proposal:
                        proposal = json.loads((root / args.proposal).read_text(encoding="utf-8-sig"))
                        report = evidence.validate_proposal(proposal, records, context)
                    else:
                        report = evidence.validate_records(records, context)
                else:
                    report = evidence.propose(records, context, args.requirement, args.target, args.name, args.description, args.id)
        else:
            from typing import Any, Callable
            functions: dict[str, Callable[..., Any]] = {
                "prepare-workcopy": lifecycle.prepare,
                "checkpoint": lifecycle.checkpoint,
                "restore": lifecycle.restore,
                "diff": lifecycle.diff_workcopy,
                "verify-noop": lifecycle.verify_noop,
            }
            arguments = [root, args.name]
            if hasattr(args, "destination"):
                arguments.append(args.destination)
            report = functions[args.command](*arguments)
    except Exception as error:
        print(f"seh: {type(error).__name__}: {error}", file=sys.stderr)
        return 1
    if args.json or args.command != "inspect":
        print(json.dumps(report, indent=2, ensure_ascii=True, sort_keys=True))
    else:
        print(f"Model: {report['model']['name']}")
        print(f"ID: {report['model']['id']}")
        if report["model"].get("backend") == "sysmlv2":
            print(f"Backend: sysmlv2 ({report['environment'].get('parser', 'seh.backends.sysmlv2')})")
            print(f"Files: {', '.join(report['model'].get('files', []))}")
            print(f"Elements: {report['element_count']}")
            print(
                f"Diagnostics: {len(report.get('syntax_diagnostics', []))} syntax, "
                f"{len(report.get('semantic_diagnostics', []))} semantic"
            )
            label = report.get("workcopy", "Reference")
            print(f"{label}: {len(report['resources'])} files verified; source unchanged")
        else:
            print(f"Environment: Python {report['environment']['python']}, capellambse {report['environment']['capellambse']}")
            print("Layers: " + ", ".join(key for key, value in report['layers'].items() if value))
            print(f"Elements: {report['element_count']} (includes diagram descriptors)")
            print(f"Diagrams: {report['diagram_count']}")
            label = report.get("workcopy", "Reference")
            print(f"{label}: {len(report['resources'])} files verified; source unchanged")
            print("Native Capella / engineering validation: not run")
        print("Types:")
        for name, count in report['type_counts'].items():
            print(f"  {name}: {count}")
        if report['warnings']:
            print("Library warnings (deduplicated):")
            for warning in report['warnings']:
                print(f"  {warning}")
    return 1 if report.get("passed") is False else 0


if __name__ == "__main__":
    raise SystemExit(main())
