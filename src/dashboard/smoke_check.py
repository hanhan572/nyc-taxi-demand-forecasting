"""Headless smoke test for the dashboard (used in CI and inside Docker).

Writes tiny SYNTHETIC fixtures (clearly not real data or model output) to a
temporary directory, points the app at them, runs every section with
Streamlit's AppTest, and exits non-zero on any exception or error message.

    python -m src.dashboard.smoke_check
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

from streamlit.testing.v1 import AppTest

APP_PATH = Path(__file__).resolve().parent / "app.py"


def run_app(data_dir: Path, forecast_dir: Path) -> AppTest:
    os.environ["DASHBOARD_DATA_DIR"] = str(data_dir)
    os.environ["DASHBOARD_FORECAST_DIR"] = str(forecast_dir)
    return AppTest.from_file(str(APP_PATH), default_timeout=60).run()


def main() -> int:
    repo_root = APP_PATH.parents[2]
    if str(repo_root) not in sys.path:
        sys.path.insert(0, str(repo_root))

    from src.dashboard.fixtures import write_fixture, write_forecast_fixture

    with tempfile.TemporaryDirectory() as tmp:
        data_dir = Path(tmp) / "data"
        forecast_dir = Path(tmp) / "forecasting"
        write_fixture(data_dir)
        write_forecast_fixture(forecast_dir / "fixture_run")
        at = run_app(data_dir, forecast_dir)

        problems = []
        if at.exception:
            problems.append(f"exceptions: {[e.message for e in at.exception]}")
        if at.error:
            problems.append(f"st.error shown: {[e.value for e in at.error]}")
        if len(at.tabs) != 6:
            problems.append(f"expected 6 tabs, found {len(at.tabs)}")
        if not any("Forecast run" == sb.label for sb in at.selectbox):
            problems.append("forecast section did not load the fixture run")

        # Run one offline Assistant lookup so a missing dependency (e.g. polars
        # in the Docker image) fails the check instead of passing silently.
        if not at.exception:
            at.button(key="assistant_run").click().run()
            response = at.session_state["assistant_response"] if "assistant_response" in at.session_state else {}
            if response.get("status") != "ok":
                problems.append(f"assistant lookup did not succeed: {response.get('code')} "
                                f"{str(response.get('answer'))[:120]}")
            if at.exception:
                problems.append(f"exceptions after assistant lookup: {[e.message for e in at.exception]}")

        if problems:
            print("SMOKE CHECK FAILED:", *problems, sep="\n  ")
            return 1
        print(f"SMOKE CHECK PASSED: {len(at.tabs)} tabs rendered, "
              f"{len(at.metric)} metrics, assistant lookup ok, no exceptions (synthetic fixture).")
        return 0


if __name__ == "__main__":
    sys.exit(main())
