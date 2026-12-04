from pathlib import Path
import pandas as pd
from api.op import Type, load_ops_from_dot as load_graph
from api.module import load_modules
from scheduler import list_scheduler as schedule
from router import route, convert_to_protocol
from placer import left_edge_bind_modules as place

AVAILABLE_MODULES: dict[Type, int] = {
    Type.MIX: 1,
    Type.INPUT_0: 1,
    Type.INPUT_1: 1,
    Type.OUTPUT: 1,
    Type.STORAGE: 3,
    Type.WASTE: 1,
}

EXPERIMENTS_ROOT = Path("paper_graphs")
OUTPUT_CSV = "all_experiments_metrics.csv"


def parse_graph_metadata(input_graph: Path) -> int | None:
    """Return target concentration inferred from file stem."""
    parts = input_graph.stem.split("_")
    target_concentration = int(parts[0]) if len(parts) > 1 else None
    return target_concentration


def has_input_1_ancestor(op, memo: dict[str, bool]) -> bool:
    """Return True if op has any INPUT_1 ancestor in the operation DAG."""
    if op.id in memo:
        return memo[op.id]
    if op.type == Type.INPUT_1:
        memo[op.id] = True
        return True
    for parent in op.parents:
        if has_input_1_ancestor(parent, memo):
            memo[op.id] = True
            return True
    memo[op.id] = False
    return False


def compute_reactant_fraction(op, memo: dict[str, float]) -> float:
    """Return the reactant fraction (from INPUT_1) carried by op's droplet output."""
    if op.id in memo:
        return memo[op.id]

    if op.type == Type.INPUT_1:
        memo[op.id] = 1.0
        return 1.0
    if op.type == Type.INPUT_0:
        memo[op.id] = 0.0
        return 0.0
    if not op.parents:
        memo[op.id] = 0.0
        return 0.0

    parent_fractions = [compute_reactant_fraction(parent, memo) for parent in op.parents]
    fraction = sum(parent_fractions) / len(parent_fractions)
    memo[op.id] = fraction
    return fraction


def compute_reactant_and_waste_metrics(scheduled_ops) -> tuple[int, float, int]:
    """Compute reactant usage, reactant waste, and total waste droplets."""
    reactant_usage = len([op for op in scheduled_ops if op.type == Type.INPUT_1])
    waste_ops = [op for op in scheduled_ops if op.type == Type.WASTE]
    total_waste_droplets = len(waste_ops)

    fraction_memo: dict[str, float] = {}
    reactant_waste = 0.0
    for op in waste_ops:
        reactant_waste += compute_reactant_fraction(op, fraction_memo)

    return reactant_usage, reactant_waste, total_waste_droplets


rows: list[dict[str, object]] = []

experiment_dirs = sorted([p for p in EXPERIMENTS_ROOT.iterdir() if p.is_dir()])

for experiment_dir in experiment_dirs:
    experiment = experiment_dir.name
    for input_graph in sorted(experiment_dir.glob("*.result")):
        target_concentration = parse_graph_metadata(input_graph)
        modules = []
        scheduled_ops = []
        routes = []
        try:
            modules = load_modules("modules.json")
            op_list = load_graph(input_graph)
        except Exception as e:
            print(f"Error loading {input_graph}: {e}")
            rows.append(
                {
                    "Experiment": experiment,
                    "Target Concentration": target_concentration,
                    "Steps": "FAILED_LOAD",
                    "Mixing Ops": "FAILED_LOAD",
                    "Storage Ops": "FAILED_LOAD",
                    "Concurrent Storage Use": "FAILED_LOAD",
                    "Reactant Usage": "FAILED_LOAD",
                    "Reactant Waste": "FAILED_LOAD",
                    "Total Waste Droplets": "FAILED_LOAD",
                }
            )
            continue

        reactant_usage, reactant_waste, total_waste_droplets = compute_reactant_and_waste_metrics(
            op_list
        )

        mixing_ops = [op for op in op_list if op.type == Type.MIX]
        num_mixing_ops = len(mixing_ops)

        try:
            scheduled_ops = schedule(op_list, AVAILABLE_MODULES, 100)
        except Exception as e:
            print(f"Error processing {input_graph}: {e}")
            rows.append(
                {
                    "Experiment": experiment,
                    "Target Concentration": target_concentration,
                    "Steps": "FAILED_SCHED",
                    "Mixing Ops": num_mixing_ops,
                    "Storage Ops": "FAILED_SCHED",
                    "Concurrent Storage Use": "FAILED_SCHED",
                    "Reactant Usage": reactant_usage,
                    "Reactant Waste": reactant_waste,
                    "Total Waste Droplets": total_waste_droplets,
                }
            )
            continue
        
        storage_ops = [op for op in scheduled_ops if op.type == Type.STORAGE]
        num_storage_ops = len(storage_ops)
        try:
            place(scheduled_ops, modules, list(AVAILABLE_MODULES.keys()))
        except Exception as e:
            print(f"Error during placement for {input_graph}: {e}")
            rows.append(
                {
                    "Experiment": experiment,
                    "Target Concentration": target_concentration,
                    "Steps": "FAILED_PLACE",
                    "Mixing Ops": num_mixing_ops,
                    "Storage Ops": num_storage_ops,
                    "Concurrent Storage Use": "FAILED_PLACE",
                    "Reactant Usage": reactant_usage,
                    "Reactant Waste": reactant_waste,
                    "Total Waste Droplets": total_waste_droplets,
                }
            )
            continue

        max_mods = 0
        for i in range(scheduled_ops[-1].end_time + 1):
            parallel_ops = []
            for op in storage_ops:
                if op.start_time <= i < op.end_time:
                    parallel_ops.append(op)
            max_mods = max(len(parallel_ops), max_mods)

        try:
            routes = route(scheduled_ops, modules)
        except Exception as e:
            print(f"Error during routing for {input_graph}: {e}")
            rows.append(
                {
                    "Experiment": experiment,
                    "Target Concentration": target_concentration,
                    "Steps": "FAILED_ROUTE",
                    "Mixing Ops": num_mixing_ops,
                    "Storage Ops": num_storage_ops,
                    "Concurrent Storage Use": max_mods,
                    "Reactant Usage": reactant_usage,
                    "Reactant Waste": reactant_waste,
                    "Total Waste Droplets": total_waste_droplets,
                }
            )
            continue

        try:
            protocol = convert_to_protocol(scheduled_ops, modules, routes)
        except Exception as e:
            print(f"Error during protocol conversion for {input_graph}: {e}")
            rows.append(
                {
                    "Experiment": experiment,
                    "Target Concentration": target_concentration,
                    "Steps": "FAILED_CONVERT",
                    "Mixing Ops": num_mixing_ops,
                    "Storage Ops": num_storage_ops,
                    "Concurrent Storage Use": max_mods,
                    "Reactant Usage": reactant_usage,
                    "Reactant Waste": reactant_waste,
                    "Total Waste Droplets": total_waste_droplets,
                }
            )
            continue

        rows.append(
            {
                "Experiment": experiment,
                "Target Concentration": target_concentration,
                "Steps": len(protocol),
                "Mixing Ops": num_mixing_ops,
                "Storage Ops": num_storage_ops,
                "Concurrent Storage Use": max_mods,
                "Reactant Usage": reactant_usage,
                "Reactant Waste": reactant_waste,
                "Total Waste Droplets": total_waste_droplets,
            }
        )

metrics_df = pd.DataFrame(rows)
metrics_df["_Target Concentration Sort"] = pd.to_numeric(
    metrics_df["Target Concentration"], errors="coerce"
)
metrics_df = (
    metrics_df.sort_values(
        ["Experiment", "_Target Concentration Sort"],
        kind="stable",
        na_position="last",
    )
    .drop(columns=["_Target Concentration Sort"])
    .reset_index(drop=True)
)
metrics_df.to_csv(OUTPUT_CSV, index=False)

print(metrics_df)
print(f"Saved aggregated metrics to {OUTPUT_CSV}")


