from __future__ import annotations

from pathlib import Path

import matplotlib.dates as mdates
import matplotlib.pyplot as plt
import pandas as pd

from ade_insight.io.pressure_log import LIQUID, SUCTION


def _shade_running(ax, ts: pd.DataFrame) -> None:
    if "compressor_on" not in ts:
        return
    ax.fill_between(
        pd.to_datetime(ts["time"]),
        0,
        1,
        where=ts["compressor_on"].to_numpy(dtype=bool),
        step="post",
        transform=ax.get_xaxis_transform(),
        color="#2a9d8f",
        alpha=0.08,
        lw=0,
    )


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


def _finish(fig, axes, t: pd.Series, out_path: str | Path) -> Path:
    for ax in axes:
        ax.grid(True, alpha=0.3)
        if ax.get_legend_handles_labels()[0]:
            ax.legend(loc="upper left", fontsize=8, ncol=4, framealpha=0.85)
    axes[-1].xaxis.set_major_formatter(mdates.DateFormatter("%d %b %H:%M", tz=t.dt.tz))
    axes[-1].set_xlabel("Time (shaded: compressor running)")
    fig.tight_layout()
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, dpi=130)
    plt.close(fig)
    return out_path


def plot_electrical_diagnostics(
    power: pd.DataFrame,
    state: pd.DataFrame,
    out_path: str | Path,
    *,
    title: str,
    voltage_band: tuple[float, float] | None = None,
) -> Path:
    """Power with starts marked, current, and supply voltage / power factor vs time."""
    t = pd.to_datetime(power["time"])
    fig, axes = plt.subplots(3, 1, figsize=(12, 8.4), sharex=True)
    shade = pd.DataFrame({"time": state["time"], "compressor_on": state["compressor_on"]})

    ax = axes[0]
    ax.plot(t, power["power_W"], color="#2f3b52", lw=0.8, label="Power")
    starts = state["compressor_on"] & ~state["compressor_on"].shift(fill_value=True)
    st = pd.to_datetime(state["time"])[starts.to_numpy()]
    ax.plot(
        st,
        power["power_W"].to_numpy()[starts.to_numpy()],
        "v",
        color="#d62828",
        ms=4,
        label="Start",
    )
    ax.set_ylabel("Power (W)")
    ax.set_title(title)

    ax = axes[1]
    if "current_A" in power:
        ax.plot(t, power["current_A"], color="#f77f00", lw=0.8, label="Current")
    ax.set_ylabel("Current (A)")

    ax = axes[2]
    if "voltage_V" in power:
        ax.plot(t, power["voltage_V"], color="#1d4ed8", lw=0.8, label="Voltage")
    if voltage_band is not None:
        for v in voltage_band:
            ax.axhline(v, color="#1d4ed8", ls=":", lw=1)
    ax.set_ylabel("Voltage (V)")
    if "power_factor" in power:
        pf_ax = ax.twinx()
        pf = power["power_factor"].where(state["compressor_on"].to_numpy())
        pf_ax.plot(t, pf, color="#2a9d8f", lw=0.8, label="PF (running)")
        pf_ax.set_ylabel("Power factor")
        pf_ax.set_ylim(0, 1.05)
        pf_ax.legend(loc="upper right", fontsize=8)
    heater = state.get("defrost_heater")
    for ax in axes:
        _shade_running(ax, shade)
        if heater is not None and heater.any():
            ax.fill_between(
                pd.to_datetime(state["time"]),
                0,
                1,
                where=heater.to_numpy(dtype=bool),
                step="post",
                transform=ax.get_xaxis_transform(),
                color="#f77f00",
                alpha=0.25,
                lw=0,
                label="Defrost heater" if ax is axes[0] else None,
            )
    return _finish(fig, axes, t, out_path)


_AIR_LABELS = {"ambient_temp_c": "Ambient (room)"}


def plot_system_temperatures(
    frame: pd.DataFrame,
    state: pd.DataFrame | None,
    out_path: str | Path,
    *,
    title: str,
    labels: dict[str, str],
) -> Path:
    """F-channel temperatures vs time: refrigerant circuit (top) and air side (bottom)."""
    from ade_insight.diagnostics.channels import CHANNEL_LABELS

    t = pd.to_datetime(frame["time"])
    refrigerant_cols = [
        "discharge_temp_c",
        "compressor_shell_temp_c",
        "liquid_line_temp_c",
        "filter_drier_temp_c",
        "suction_line_temp_c",
        "evaporator_outlet_temp_c",
        "evaporator_inlet_temp_c",
    ]
    air_cols = [
        "condenser_air_out_c",
        "condenser_air_in_c",
        "ambient_temp_c",
        "evaporator_air_in_c",
        "evaporator_air_out_c",
    ]
    fig, axes = plt.subplots(2, 1, figsize=(12, 7), sharex=True)
    for ax, cols, ylabel in (
        (axes[0], refrigerant_cols, "Refrigerant circuit (°C)"),
        (axes[1], air_cols, "Air (°C)"),
    ):
        for col in cols:
            if col in frame and frame[col].notna().any():
                name = labels.get(col) or CHANNEL_LABELS.get(col) or _AIR_LABELS.get(col, col)
                ax.plot(t, frame[col], lw=0.8, label=name)
        ax.set_ylabel(ylabel)
    axes[0].set_title(title)
    if state is not None:
        for ax in axes:
            _shade_running(ax, state)
    return _finish(fig, axes, t, out_path)
