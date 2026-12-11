from __future__ import annotations

from pathlib import Path

import matplotlib.dates as mdates
import matplotlib.pyplot as plt
import pandas as pd

from ade_insight.io.pressure_log import LIQUID, SUCTION


def _shade_running(ax, ts: pd.DataFrame) -> None:
    if "compressor_on" not in ts:
        return
    on = ts["compressor_on"].to_numpy()
    t = pd.to_datetime(ts["time"])
    start = None
    for i, flag in enumerate(on):
        if flag and start is None:
            start = t.iloc[i]
        if (not flag or i == len(on) - 1) and start is not None:
            ax.axvspan(start, t.iloc[i], color="#2a9d8f", alpha=0.08, lw=0)
            start = None


def plot_pressure_diagnostics(ts: pd.DataFrame, out_path: str | Path, *, title: str) -> Path:
    """Pressures, saturation temperatures and (if present) superheat/subcooling vs time."""
    derived = [
        c
        for c in (
            "compressor_superheat_k",
            "evaporator_superheat_k",
            "subcooling_k",
            "discharge_superheat_k",
        )
        if c in ts and ts[c].notna().any()
    ]
    rows = 3 if derived else 2
    fig, axes = plt.subplots(rows, 1, figsize=(12, 3.2 * rows), sharex=True)
    t = pd.to_datetime(ts["time"])

    ax = axes[0]
    ax.plot(t, ts[LIQUID], label="High side", color="#d62828", lw=1)
    ax.plot(t, ts[SUCTION], label="Suction", color="#1d4ed8", lw=1)
    ax.set_ylabel("Pressure (bar abs)")
    ax.set_title(title)

    ax = axes[1]
    ax.plot(t, ts["condensing_temp_c"], label="Condensing (bubble)", color="#d62828", lw=1)
    ax.plot(t, ts["evaporating_temp_c"], label="Evaporating (dew)", color="#1d4ed8", lw=1)
    for col, label, colour in (
        ("discharge_temp_c", "F3 discharge", "#f77f00"),
        ("liquid_line_temp_c", "F4 condenser out", "#9d0208"),
        ("suction_line_temp_c", "F11 comp suction", "#0096c7"),
        ("evaporator_outlet_temp_c", "F2 evap out", "#48cae4"),
    ):
        if col in ts and ts[col].notna().any():
            ax.plot(t, ts[col], label=label, color=colour, lw=0.8, ls="--")
    ax.set_ylabel("Temperature (°C)")

    if derived:
        ax = axes[2]
        for col in derived:
            ax.plot(t, ts[col], label=col.removesuffix("_k").replace("_", " "), lw=1)
        ax.axhline(0, color="black", lw=0.5)
        ax.set_ylabel("K")

    for ax in axes:
        _shade_running(ax, ts)
        ax.grid(True, alpha=0.3)
        ax.legend(loc="upper left", fontsize=8, ncol=3, framealpha=0.85)
    axes[-1].xaxis.set_major_formatter(mdates.DateFormatter("%d %b %H:%M", tz=t.dt.tz))
    axes[-1].set_xlabel("Time (shaded: compressor running)")
    fig.tight_layout()
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, dpi=130)
    plt.close(fig)
    return out_path
