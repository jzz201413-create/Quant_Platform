import argparse
import json
from pathlib import Path
from .config import load_config
from .catalog import build_catalog
from .pipeline import run


def main():
    parser = argparse.ArgumentParser(prog="quant-factor")
    commands = parser.add_subparsers(dest="command", required=True)
    mining = commands.add_parser("mine", help="Run a leakage-aware factor study")
    mining.add_argument("--config", type=Path, required=True)
    mining.add_argument("--output", type=Path, required=True)
    catalog = commands.add_parser("catalog", help="List Qlib and generated factor candidates")
    catalog.add_argument("--no-alpha158", action="store_true")
    catalog.add_argument("--fundamental-fields", nargs="*", default=[], help="Native Qlib PIT field names, e.g. fund_roe_ttm_avg_q")
    modeling = commands.add_parser("model", help="Train and evaluate multi-factor models from an existing study")
    modeling.add_argument("--study", type=Path, required=True)
    modeling.add_argument("--output", type=Path, required=True)
    modeling.add_argument("--models", help="Comma-separated model names; default: all")
    modeling.add_argument("--seed", type=int, default=42)
    modeling.add_argument("--threads", type=int, default=1)
    modeling.add_argument("--min-assets", type=int, default=5)
    modeling.add_argument("--params", type=Path, help="Optional JSON model parameter overrides")
    commands.add_parser("models", help="List available models and implementations")
    dashboard = commands.add_parser("dashboard", help="Start the localhost-only research dashboard")
    dashboard.add_argument("--run-root", type=Path, default=Path("runs"), help="Folder containing completed study/model runs")
    dashboard.add_argument("--port", type=int, default=8766)
    args = parser.parse_args()
    if args.command == "mine":
        result = run(load_config(args.config), args.output)
        print(json.dumps({"run_id": result["run_id"], "candidates": result["candidate_count"],
                          "selected": result["selected_count"], "fundamental_candidates":result["fundamental_candidate_count"], "output": str(args.output)}, indent=2))
    elif args.command == "model":
        from .models import DEFAULT_MODELS
        from .model_pipeline import run_models
        names = tuple(n.strip() for n in args.models.split(",")) if args.models else DEFAULT_MODELS
        overrides = json.loads(args.params.read_text(encoding="utf-8")) if args.params else {}
        result = run_models(args.study, args.output, names, args.seed, args.threads, args.min_assets, overrides)
        print(json.dumps({"run_id":result["run_id"],"models":result["model_count"],
                          "features":result["feature_count"],"output":str(args.output)},indent=2))
    elif args.command == "dashboard":
        from .dashboard.app import serve
        serve(args.run_root, args.port)
    elif args.command == "models":
        from .models import MODEL_SPECS
        print(json.dumps([spec.__dict__ for spec in MODEL_SPECS],indent=2))
    else:
        print(json.dumps([f.__dict__ for f in build_catalog(not args.no_alpha158, fundamental_fields=args.fundamental_fields)], indent=2))


if __name__ == "__main__":
    main()
