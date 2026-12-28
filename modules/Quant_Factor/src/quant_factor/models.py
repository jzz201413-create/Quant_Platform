"""Model registry: native Qlib regressors and sklearn models with Qlib interface."""
from dataclasses import dataclass

import numpy as np
import pandas as pd
from qlib.data.dataset.handler import DataHandlerLP
from qlib.model.base import Model
from qlib.contrib.model.xgboost import XGBModel


@dataclass(frozen=True)
class ModelSpec:
    name: str
    family: str
    implementation: str


MODEL_SPECS = (
    ModelSpec("ols", "linear", "qlib.contrib.model.linear.LinearModel"),
    ModelSpec("ridge", "linear", "qlib.contrib.model.linear.LinearModel"),
    ModelSpec("lasso", "linear", "qlib.contrib.model.linear.LinearModel"),
    ModelSpec("nnls", "linear", "qlib.contrib.model.linear.LinearModel"),
    ModelSpec("elastic_net", "linear", "sklearn.linear_model.ElasticNet via Qlib Model"),
    ModelSpec("random_forest", "nonlinear_tree", "sklearn.ensemble.RandomForestRegressor via Qlib Model"),
    ModelSpec("lightgbm", "nonlinear_boosting", "qlib.contrib.model.gbdt.LGBModel"),
    ModelSpec("xgboost", "nonlinear_boosting", "qlib.contrib.model.xgboost.XGBModel (best-iteration prediction)"),
)
DEFAULT_MODELS = tuple(spec.name for spec in MODEL_SPECS)


class SklearnModel(Model):
    """Thin adapter; Qlib DatasetH supplies data, sklearn supplies estimator."""

    def __init__(self, estimator):
        self.estimator = estimator

    def fit(self, dataset, reweighter=None):
        if reweighter is not None:
            raise NotImplementedError("Sample reweighting is not available in this adapter")
        train = dataset.prepare("train", col_set=["feature", "label"], data_key=DataHandlerLP.DK_L)
        self.estimator.fit(train["feature"].to_numpy(), train["label"].to_numpy().ravel())
        return self

    def predict(self, dataset, segment="test"):
        features = dataset.prepare(segment, col_set="feature", data_key=DataHandlerLP.DK_I)
        return pd.Series(self.estimator.predict(features.to_numpy()), index=features.index)


class BestIterationXGBModel(XGBModel):
    """Reuse Qlib XGBModel fit; honor validation-selected best iteration at inference."""

    def predict(self, dataset, segment="test"):
        import xgboost as xgb
        if self.model is None:
            raise ValueError("Model is not fitted")
        features = dataset.prepare(segment, col_set="feature", data_key=DataHandlerLP.DK_I)
        matrix = xgb.DMatrix(features.to_numpy())
        best = getattr(self.model,"best_iteration",None)
        options = {"iteration_range": (0, best+1)} if best is not None else {}
        return pd.Series(self.model.predict(matrix,**options),index=features.index)


def make_model(name, seed=42, threads=1, overrides=None):
    """Construct an allowlisted model with documented deterministic CPU presets."""
    from qlib.contrib.model.linear import LinearModel
    from sklearn.linear_model import ElasticNet
    from sklearn.ensemble import RandomForestRegressor

    overrides = dict(overrides or {})
    if name in {"ols", "ridge", "lasso", "nnls"}:
        defaults = {"estimator": name, "fit_intercept": True, "include_valid": False}
        if name in {"ridge", "lasso"}:
            defaults["alpha"] = .0001 if name == "lasso" else 1.
        permitted = {"alpha"} if name in {"ridge", "lasso"} else set()
        constructor = LinearModel
    elif name == "elastic_net":
        defaults = {"alpha": .0001, "l1_ratio": .5, "max_iter": 5000, "random_state": seed}
        permitted = {"alpha", "l1_ratio", "max_iter"}
        constructor = lambda **p: SklearnModel(ElasticNet(**p))
    elif name == "random_forest":
        defaults = {"n_estimators": 100, "max_depth": 8, "min_samples_leaf": 10,
                    "n_jobs": threads, "random_state": seed, "max_features": 1.0}
        permitted = {"n_estimators", "max_depth", "min_samples_leaf", "max_features"}
        constructor = lambda **p: SklearnModel(RandomForestRegressor(**p))
    elif name == "lightgbm":
        from qlib.contrib.model.gbdt import LGBModel
        defaults = {"loss": "mse", "early_stopping_rounds": 20, "num_boost_round": 200,
                    "learning_rate": .05, "num_leaves": 15, "min_data_in_leaf": 20,
                    "num_threads": threads, "seed": seed, "deterministic": True,
                    "force_col_wise": True, "device_type": "cpu"}
        permitted = {"early_stopping_rounds", "num_boost_round", "learning_rate", "num_leaves",
                     "min_data_in_leaf", "max_depth", "lambda_l1", "lambda_l2"}
        constructor = LGBModel
    elif name == "xgboost":
        defaults = {"objective":"reg:squarederror","eval_metric":"rmse","max_depth":4,
                    "eta":.05,"nthread":threads,"seed":seed,"tree_method":"hist","device":"cpu",
                    "num_boost_round":200,"early_stopping_rounds":20}
        permitted = {"max_depth","eta","min_child_weight","lambda","alpha","subsample","colsample_bytree",
                     "num_boost_round","early_stopping_rounds"}
        constructor = lambda **p: BestIterationXGBModel(**{
            k:v for k,v in p.items() if k not in {"num_boost_round","early_stopping_rounds"}})
    else:
        raise ValueError(f"Unknown model {name!r}; allowed: {', '.join(DEFAULT_MODELS)}")
    if overrides.keys() - permitted:
        raise ValueError(f"Unsupported parameter(s) for {name}: {sorted(overrides.keys()-permitted)}")
    params = {**defaults, **overrides}
    if any(isinstance(v, float) and not np.isfinite(v) for v in params.values()):
        raise ValueError("Model parameters must be finite")
    return constructor(**params), params


def feature_importance(model, columns):
    """Return signed linear coefficients or nonnegative tree feature importance."""
    if hasattr(model, "coef_"):
        values, kind = model.coef_, "coefficient"
    elif isinstance(model, SklearnModel):
        estimator = model.estimator
        if hasattr(estimator, "coef_"):
            values, kind = estimator.coef_, "coefficient"
        elif hasattr(estimator, "feature_importances_"):
            values, kind = estimator.feature_importances_, "impurity_importance"
        else:
            return None
    elif hasattr(model, "model") and hasattr(model.model, "feature_importance"):
        values, kind = model.model.feature_importance(importance_type="gain"), "gain_importance"
    elif isinstance(model, XGBModel):
        best = getattr(model.model,"best_iteration",None)
        booster = model.model[:best+1] if best is not None else model.model
        gains = booster.get_score(importance_type="gain")
        values, kind = [gains.get(f"f{i}",0.) for i in range(len(columns))], "gain_importance"
    else:
        return None
    return pd.DataFrame({"factor": columns, "value": np.asarray(values).ravel(), "kind": kind})
