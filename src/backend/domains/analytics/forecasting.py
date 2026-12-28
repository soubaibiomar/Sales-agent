"""
Advisory Sales & Revenue Forecasting Engine.
Implements Double Exponential Smoothing (Holt's Linear Trend) and Moving Average baselines.
Computes prediction intervals (80% CI) and historical backtest error metrics (MAE, RMSE, MAPE).
Enforces Invariant: Forecasts are strictly advisory and non-authoritative.
(Controls 05, 42, 64; Invariant 2, 7)
"""
import math
from typing import List, Dict, Any, Tuple, Optional
from datetime import date, timedelta


class ForecastingEngine:
    """
    Statistically grounded, advisory sales forecasting.
    Never mutates commercial truth; outputs advisory forecasts with uncertainty bounds.
    """

    @staticmethod
    def moving_average(series: List[float], window_size: int = 7) -> List[float]:
        """Calculates simple moving average for baseline comparison."""
        if not series or window_size <= 0:
            return []
        result = []
        for i in range(len(series)):
            window = series[max(0, i - window_size + 1): i + 1]
            result.append(sum(window) / len(window))
        return result

    @staticmethod
    def holt_linear_exponential_smoothing(
        series: List[float],
        alpha: float = 0.3,
        beta: float = 0.1,
        periods_ahead: int = 14
    ) -> Tuple[List[float], List[float], List[float], float]:
        """
        Fits Holt's two-parameter linear trend model.
        Returns:
        - fitted_values (historical in-sample fit)
        - forecasts (out-of-sample point predictions)
        - errors (in-sample residuals)
        - residual_std (sample standard deviation of residuals for confidence bounds)
        """
        n = len(series)
        if n < 2:
            val = series[0] if n == 1 else 0.0
            return [val], [val] * periods_ahead, [0.0], 0.0

        # Initialize level and trend
        level = series[0]
        trend = series[1] - series[0]

        fitted = [level]
        residuals = [0.0]

        for t in range(1, n):
            last_level = level
            last_trend = trend
            actual = series[t]

            # In-sample one-step ahead forecast
            one_step_forecast = last_level + last_trend
            fitted.append(one_step_forecast)
            residuals.append(actual - one_step_forecast)

            # Update level and trend
            level = alpha * actual + (1.0 - alpha) * (last_level + last_trend)
            trend = beta * (level - last_level) + (1.0 - beta) * last_trend

        # Generate future forecasts: F_{t+h} = level + h * trend
        forecasts = []
        for h in range(1, periods_ahead + 1):
            pred = max(0.0, level + h * trend)
            forecasts.append(pred)

        # Compute residual standard error
        variance = sum(r * r for r in residuals[1:]) / max(1, (n - 2))
        residual_std = math.sqrt(variance)

        return fitted, forecasts, residuals, residual_std

    @classmethod
    def evaluate_backtest(cls, actual: List[float], fitted: List[float]) -> Dict[str, float]:
        """Calculates backtest validation error metrics: MAE, RMSE, and MAPE."""
        if not actual or not fitted or len(actual) != len(fitted):
            return {"mae": 0.0, "rmse": 0.0, "mape_pct": 0.0}

        n = len(actual)
        abs_errors = [abs(a - f) for a, f in zip(actual, fitted)]
        sq_errors = [(a - f) ** 2 for a, f in zip(actual, fitted)]
        
        # Percentage error avoiding division by zero
        pct_errors = [
            abs(a - f) / a for a, f in zip(actual, fitted) if a > 0
        ]

        mae = sum(abs_errors) / n
        rmse = math.sqrt(sum(sq_errors) / n)
        mape = (sum(pct_errors) / len(pct_errors) * 100.0) if pct_errors else 0.0

        return {
            "mae": round(mae, 2),
            "rmse": round(rmse, 2),
            "mape_pct": round(mape, 2)
        }

    @classmethod
    def holdout_backtest(
        cls,
        values: List[float],
        alpha: float = 0.35,
        beta: float = 0.15,
        holdout: Optional[int] = None
    ) -> Dict[str, Any]:
        """
        Out-of-sample backtest (inspection finding F-31): fit on the first part of the
        series only, forecast the held-out tail, and compare with naive baselines fitted
        on the same training window. In-sample fit error is not a measure of accuracy.
        """
        n = len(values)
        k = holdout if holdout is not None else min(14, n // 4)
        if n < 8 or k < 2:
            return {"status": "INSUFFICIENT_HISTORY", "sample_size_days": n, "holdout_days": 0}
        train, test = values[:-k], values[-k:]
        _, model_fc, _, _ = cls.holt_linear_exponential_smoothing(train, alpha=alpha, beta=beta, periods_ahead=k)
        naive_fc = [train[-1]] * k
        window = train[-7:] if len(train) >= 7 else train
        ma_fc = [sum(window) / len(window)] * k
        model_m = cls.evaluate_backtest(test, list(model_fc))
        naive_m = cls.evaluate_backtest(test, naive_fc)
        ma_m = cls.evaluate_backtest(test, ma_fc)
        return {
            "status": "OK",
            "method": "single-origin holdout (train on first n-k days, forecast last k days)",
            "sample_size_days": n,
            "training_days": len(train),
            "holdout_days": k,
            "model_metrics": model_m,
            "naive_last_value_metrics": naive_m,
            "moving_average_7_metrics": ma_m,
            "beats_best_baseline": model_m["rmse"] < min(naive_m["rmse"], ma_m["rmse"]),
        }

    @staticmethod
    def _error_metrics(actual: List[float], predicted: List[float]) -> Dict[str, Optional[float]]:
        """MAE, RMSE, sMAPE (%) and WAPE (%) over pooled out-of-sample points. sMAPE skips 0/0 pairs; WAPE is
        undefined (None) when every actual value is zero."""
        n = len(actual)
        if not n:
            return {"mae": None, "rmse": None, "smape_pct": None, "wape_pct": None, "points": 0}
        err = [a - p for a, p in zip(actual, predicted)]
        sm = [2 * abs(a - p) / (abs(a) + abs(p)) for a, p in zip(actual, predicted) if (abs(a) + abs(p)) > 0]
        total = sum(abs(a) for a in actual)
        return {
            "mae": round(sum(abs(e) for e in err) / n, 2),
            "rmse": round(math.sqrt(sum(e * e for e in err) / n), 2),
            "smape_pct": round(sum(sm) / len(sm) * 100.0, 2) if sm else None,
            "wape_pct": round(sum(abs(e) for e in err) / total * 100.0, 2) if total > 0 else None,
            "points": n,
        }

    @classmethod
    def walk_forward_backtest(
        cls,
        values: List[float],
        horizon: int = 7,
        folds: int = 8,
        min_train: int = 14,
        alpha: float = 0.35,
        beta: float = 0.15,
    ) -> Dict[str, Any]:
        """
        C12 rolling-origin (walk-forward) backtest. For each origin the model is fitted ONLY on the days before the
        origin and forecasts the next `horizon` days; origins step back by `horizon` from the end of the series.
        Baselines fitted on the same window: naive persistence (last observed day) and seasonal naive (same weekday
        one week earlier). Metrics are pooled over all out-of-sample points; nothing is evaluated in-sample.
        """
        n = len(values)
        origins = [n - horizon * k for k in range(1, folds + 1) if n - horizon * k >= min_train]
        origins.sort()
        if not origins:
            return {"status": "INSUFFICIENT_HISTORY", "series_days": n, "required_days": min_train + horizon}
        actual, model_p, naive_p, seasonal_p, fold_rows = [], [], [], [], []
        for o in origins:
            train, test = values[:o], values[o:o + horizon]
            _, fc, _, _ = cls.holt_linear_exponential_smoothing(train, alpha=alpha, beta=beta, periods_ahead=len(test))
            naive = [train[-1]] * len(test)
            seasonal = [train[-7 + (h % 7)] if len(train) >= 7 else train[-1] for h in range(len(test))]
            actual += test
            model_p += list(fc)
            naive_p += naive
            seasonal_p += seasonal
            fold_rows.append({"origin_index": o, "train_days": len(train), "test_days": len(test)})
        model_m = cls._error_metrics(actual, model_p)
        naive_m = cls._error_metrics(actual, naive_p)
        seasonal_m = cls._error_metrics(actual, seasonal_p)
        best = min((m["wape_pct"] for m in (naive_m, seasonal_m) if m["wape_pct"] is not None), default=None)
        beats = model_m["wape_pct"] is not None and best is not None and model_m["wape_pct"] < best
        return {
            "status": "OK",
            "method": f"walk-forward, {len(origins)} origin(s), horizon {horizon} d, Holt(alpha={alpha}, beta={beta})",
            "series_days": n,
            "folds": fold_rows,
            "model_metrics": model_m,
            "naive_persistence_metrics": naive_m,
            "seasonal_naive_7_metrics": seasonal_m,
            "beats_best_baseline_wape": bool(beats),
        }

    @classmethod
    def generate_advisory_revenue_forecast(
        cls,
        historical_daily_revenue: List[Dict[str, Any]],
        periods_ahead: int = 14,
        currency: str = "MAD",
        as_of: Optional[date] = None,
    ) -> Dict[str, Any]:
        """
        Produces a complete advisory revenue forecast with backtest metrics and 80% confidence bands.

        `as_of` anchors the horizon to the caller's current date: exactly `periods_ahead` points dated
        strictly after `as_of` are emitted. Steps between the last observation and `as_of` are still
        modelled (the uncertainty keeps widening) but never returned, because a prediction for a day that
        has already happened is not a forecast. Without `as_of` the horizon starts the day after the last
        observation (previous behaviour, kept for callers that pass a complete series).
        """
        if not historical_daily_revenue:
            # Fallback for empty history
            return {
                "is_advisory": True,
                "disclaimer": "Advisory forecast only. Not an authoritative commercial or inventory state.",
                "model_name": "Holt-Linear-Trend",
                "currency": currency,
                "backtest_metrics": {"mae": 0.0, "rmse": 0.0, "mape_pct": 0.0},
                "forecast_points": []
            }

        # Extract amounts in cents
        dates = [r.get("date") for r in historical_daily_revenue]
        values = [float(r.get("gross_revenue_cents", 0)) for r in historical_daily_revenue]

        fitted, point_forecasts, residuals, residual_std = cls.holt_linear_exponential_smoothing(
            values, alpha=0.35, beta=0.15, periods_ahead=periods_ahead
        )

        # In-sample fit (how well the smoother tracks history) - NOT forecast accuracy.
        backtest = cls.evaluate_backtest(values, fitted)
        ma_baseline = cls.moving_average(values, window_size=7)
        baseline_backtest = cls.evaluate_backtest(values, ma_baseline)
        # Out-of-sample accuracy against naive baselines (F-31).
        holdout = cls.holdout_backtest(values, alpha=0.35, beta=0.15)

        last_date = date.fromisoformat(str(dates[-1])) if dates[-1] else date.today()
        gap = max(0, (as_of - last_date).days) if as_of is not None else 0
        if gap:
            # refit for the longer horizon; only the steps after as_of are emitted below
            _, point_forecasts, _, _ = cls.holt_linear_exponential_smoothing(
                values, alpha=0.35, beta=0.15, periods_ahead=periods_ahead + gap
            )
        forecast_points = []

        # 80% Confidence Interval z-score is ~1.28
        z_80 = 1.28

        for h, point in enumerate(point_forecasts, start=1):
            if h <= gap:
                continue  # dated on or before as_of: not a forecast
            f_date = last_date + timedelta(days=h)
            # Standard error widens with horizon: std * sqrt(1 + (h-1)*alpha)
            h_std = residual_std * math.sqrt(1.0 + (h - 1) * 0.35)
            lower_bound = max(0.0, point - z_80 * h_std)
            upper_bound = point + z_80 * h_std

            forecast_points.append({
                "date": str(f_date),
                "horizon_day": h,
                "predicted_revenue_cents": int(point),
                "lower_bound_cents": int(lower_bound),
                "upper_bound_cents": int(upper_bound),
                "predicted_display": f"{point / 100:.2f} {currency}",
                "lower_display": f"{lower_bound / 100:.2f} {currency}",
                "upper_display": f"{upper_bound / 100:.2f} {currency}"
            })

        return {
            "is_advisory": True,
            "disclaimer": "Advisory forecast only. Not an authoritative commercial or inventory state.",
            "model_name": "Holt-Linear-Trend-v1.0",
            "currency": currency,
            # days with recorded sales (what the UI reports as history); the fitted window may be longer
            # when the caller zero-fills days without sales
            "sample_size_days": sum(1 for v in values if v > 0),
            "observation_window_days": len(values),
            "observation_window": {"start": str(dates[0]), "end": str(last_date)},
            "forecast_anchor": {
                "as_of": str(as_of) if as_of is not None else None,
                "last_observation_date": str(last_date),
                "days_between_last_observation_and_as_of": gap,
                "horizon_start": forecast_points[0]["date"] if forecast_points else None,
                "horizon_end": forecast_points[-1]["date"] if forecast_points else None,
            },
            "in_sample_fit_metrics": backtest,
            "backtest_metrics": backtest,  # kept for API compatibility; this is in-sample fit
            "baseline_ma_metrics": baseline_backtest,
            "holdout_backtest": holdout,
            # Superiority is only claimed from held-out data, never from in-sample fit.
            "is_superior_to_baseline": bool(holdout.get("beats_best_baseline")) if holdout.get("status") == "OK" else None,
            "forecast_points": forecast_points
        }

    def forecast_holt_linear(
        self,
        series: List[float],
        horizon: int = 7,
        alpha: float = 0.3,
        beta: float = 0.1,
        confidence_level: float = 0.80
    ) -> Dict[str, Any]:
        """Convenience wrapper for Holt linear trend forecasting with prediction intervals."""
        fitted, point_forecasts, residuals, residual_std = self.holt_linear_exponential_smoothing(
            series=series, alpha=alpha, beta=beta, periods_ahead=horizon
        )
        z = 1.282 if confidence_level == 0.80 else 1.96
        lower = []
        upper = []
        for h, pt in enumerate(point_forecasts, start=1):
            h_std = residual_std * math.sqrt(1.0 + (h - 1) * 0.35)
            lb = max(0.0, pt - z * h_std)
            ub = pt + z * h_std
            lower.append(lb)
            upper.append(ub)

        backtest = self.evaluate_backtest(series, fitted)
        return {
            "point_forecasts": point_forecasts,
            "lower_bounds": lower,
            "upper_bounds": upper,
            "backtest": backtest,  # in-sample fit
            "holdout_backtest": self.holdout_backtest(series, alpha=alpha, beta=beta),
            "is_advisory": True,
            "advisory_notice": "Statistically grounded advisory forecast. Does not mutate financial or inventory truth."
        }

    def forecast_moving_average(
        self,
        series: List[float],
        horizon: int = 3,
        window_size: int = 7
    ) -> Dict[str, Any]:
        """Convenience wrapper for moving average forecasting baseline."""
        ma = self.moving_average(series, window_size=window_size)
        last_val = ma[-1] if ma else (series[-1] if series else 0.0)
        return {
            "point_forecasts": [last_val] * horizon,
            "is_advisory": True,
            "advisory_notice": "Advisory moving average baseline."
        }

    def compute_accuracy_metrics(
        self,
        actuals: List[float],
        predictions: List[float]
    ) -> Dict[str, Any]:
        """Calculates MAE, RMSE, and MAPE with sample size."""
        metrics = self.evaluate_backtest(actuals, predictions)
        metrics["sample_size"] = len(actuals)
        return metrics
