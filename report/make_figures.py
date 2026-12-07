"""Build the report figures from the captured JSON results."""

from __future__ import annotations

import json
import pathlib

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

ROOT = pathlib.Path(__file__).resolve().parents[1]
RESULTS = ROOT / "loadtest" / "results"
OUT = ROOT / "docs" / "figures"

plt.rcParams.update({"font.size": 9, "axes.spines.top": False, "axes.spines.right": False})


def load(name: str) -> dict:
    return json.loads((RESULTS / name).read_text(encoding="utf-8"))


def save(fig, name: str) -> None:
    fig.tight_layout()
    fig.savefig(OUT / name, dpi=170, facecolor="white")
    plt.close(fig)
    print("wrote", OUT / name)


def latency_chart() -> None:
    data = load("load_final.json")
    lat = data["latency_ms"]
    fig, axes = plt.subplots(1, 2, figsize=(9, 3.4))
    labels = ["p50", "p95", "p99"]
    values = [lat["p50"], lat["p95"], lat["p99"]]
    bars = axes[0].bar(labels, values, color=["#1d5c8f", "#3f7fb0", "#a8442a"])
    axes[0].set_ylabel("Latency, ms")
    axes[0].set_title("Transfer latency, 1,000 transfers")
    for bar, value in zip(bars, values):
        axes[0].text(bar.get_x() + bar.get_width() / 2, value + 150, f"{value:.0f}",
                     ha="center", va="bottom", fontsize=8)
    axes[0].set_ylim(0, max(values) * 1.18)

    axes[1].bar(["Throughput"], [data["throughput_rps"]], color="#2f6b45", width=0.5)
    axes[1].set_ylabel("Transfers per second")
    axes[1].set_title("Throughput, 30 concurrent clients")
    axes[1].text(0, data["throughput_rps"] + 0.3, f"{data['throughput_rps']:.1f}",
                 ha="center", fontsize=9)
    axes[1].set_ylim(0, data["throughput_rps"] * 1.25)
    save(fig, "load_latency.png")


def node_chart() -> None:
    before = load("node_use_before.json")
    after = load("node_use_after.json")
    names, deltas = [], []
    for b, a in zip(before["nodes"], after["nodes"]):
        names.append(b["host"])
        deltas.append(a["metrics"]["sql.query.count"] - b["metrics"]["sql.query.count"])
    total = sum(deltas) or 1
    shares = [100 * d / total for d in deltas]
    fig, ax = plt.subplots(figsize=(6.4, 3.2))
    bars = ax.bar(names, deltas, color=["#1d5c8f", "#3f7fb0", "#2f6b45"])
    for bar, share in zip(bars, shares):
        ax.text(bar.get_x() + bar.get_width() / 2, bar.get_height() + 30,
                f"{share:.1f}%", ha="center", fontsize=9)
    ax.set_ylabel("SQL statements executed")
    ax.set_title("Work per node during the 1,000-transfer run")
    ax.set_ylim(0, max(deltas) * 1.18)
    save(fig, "node_load.png")


def failover_chart() -> None:
    data = load("load_failover.json")
    counts = data["status_counts"]
    ok = counts.get("201", 0) + counts.get("200", 0)
    failures = sum(v for k, v in counts.items() if k not in ("200", "201"))
    fig, ax = plt.subplots(figsize=(5.2, 3.0))
    bars = ax.bar(["Completed", "Failed"], [ok, failures], color=["#2f6b45", "#a8442a"])
    for bar, value in zip(bars, [ok, failures]):
        ax.text(bar.get_x() + bar.get_width() / 2, bar.get_height() + 12,
                str(value), ha="center", fontsize=9)
    ax.set_ylabel("Transfers")
    ax.set_title("Transfers while roach2 was stopped for 12 s")
    ax.set_ylim(0, max(ok, failures) * 1.18)
    save(fig, "failover.png")


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    latency_chart()
    node_chart()
    failover_chart()
