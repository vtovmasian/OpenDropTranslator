from pathlib import Path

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

experiment = "flow"

path = Path(f"paper_graphs/{experiment}")

metric_csv = f"{experiment}_metrics.csv"

metric_file = open(metric_csv, "w")

metric_file.write("Graph, Steps, Num Storage Ops, Concurrent Storage Use\n")

for input_graph in path.glob("*.result"):
    graph_id = input_graph.stem.split("_")[0]
    print(f"Processing {input_graph}...")
    modules = []
    scheduled_ops = []
    routes = []
    try:
        modules = load_modules("modules.json")
        scheduled_ops = schedule(load_graph(input_graph), AVAILABLE_MODULES, 100)
    except Exception as e:
        print(f"Error processing {input_graph}: {e}")
        metric_file.write(f"{graph_id}, FAILED_SCHED, FAILED_SCHED, FAILED_SCHED\n")
        continue    

    storage_ops = [op for op in scheduled_ops if op.type == Type.STORAGE]
    num_storage_ops = len(storage_ops)
    
    try:
        place(scheduled_ops, modules, list(AVAILABLE_MODULES.keys()))
    except Exception as e:
        print(f"Error during placement for {input_graph}: {e}")
        metric_file.write(f"{graph_id}, FAILED_PLACE, {num_storage_ops}, FAILED_PLACE\n")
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
        metric_file.write(f"{graph_id}, FAILED_ROUTE, {num_storage_ops}, {max_mods}\n")
        continue
    
    try:
        protocol = convert_to_protocol(scheduled_ops, modules, routes)
    except Exception as e:
        print(f"Error during protocol conversion for {input_graph}: {e}")
        metric_file.write(f"{graph_id}, FAILED_CONVERT, {num_storage_ops}, {max_mods}\n")
        continue
    num_steps = len(protocol)

    metric_file.write(f"{graph_id}, {len(protocol)}, {num_storage_ops}, {max_mods}\n")


