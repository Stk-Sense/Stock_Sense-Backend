"""Regenerate contracts/ for the services that derive their API from code.

Each service has its own top-level "app" package, so each is exported in a subprocess.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

import yaml

from strategy_dsl import StrategyDefinition

ROOT = Path(__file__).resolve().parent.parent
SERVICES = ["market-data-service", "strategy-service", "backtest-service"]
DUMP_OPENAPI = "import json; from app.main import app; print(json.dumps(app.openapi()))"


def main() -> None:
    # Generating a schema never connects, so these only need to be well formed.
    env = {
        **os.environ,
        "DATABASE_URL": "postgresql+psycopg2://unused@localhost/unused",
        "CELERY_BROKER_URL": "memory://",
        "LOG_LEVEL": "ERROR",
    }
    for service in SERVICES:
        output = subprocess.run(
            [sys.executable, "-c", DUMP_OPENAPI],
            cwd=ROOT / "services" / service,
            env=env,
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        target = ROOT / "contracts" / "openapi" / f"{service}.v1.yaml"
        target.write_text(yaml.safe_dump(json.loads(output), sort_keys=False))
        print(f"wrote {target.relative_to(ROOT)}")

    schema_dir = ROOT / "contracts" / "strategy"
    schema_dir.mkdir(exist_ok=True)
    target = schema_dir / "definition.v1.json"
    target.write_text(json.dumps(StrategyDefinition.model_json_schema(), indent=2) + "\n")
    print(f"wrote {target.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
