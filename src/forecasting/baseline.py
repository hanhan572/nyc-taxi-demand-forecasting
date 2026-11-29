"""Untuned persistence baselines, evaluated on the same rows as XGBoost."""

import numpy as np
import pandas as pd

BASELINES = {"previous_hour": "lag_1", "previous_day": "lag_24", "previous_week": "lag_168"}


def predict_baselines(features: pd.DataFrame) -> dict[str, np.ndarray]:
    predictions = {}
    for name, column in BASELINES.items():
        values = features[column].to_numpy(dtype=float)
        if not np.isfinite(values).all() or (values < 0).any():
            raise ValueError(f"Baseline {name} requires finite, nonnegative historical lags")
        predictions[name] = values
    return predictions
