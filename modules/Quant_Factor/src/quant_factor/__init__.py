"""Qlib-backed factor research, not a trading system."""
import os

# Qlib uses MLflow for its local experiment recorder. Keep telemetry off:
# research runs must not transmit execution metadata to external services.
os.environ["MLFLOW_DISABLE_TELEMETRY"] = "true"

__version__ = "0.3.0"
