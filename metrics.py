from pathlib import Path

from translator import AVAILABLE_MODULES
from translator import max_droplets
from api.op import Type, load_ops_from_dot as load_graph
from api.module import load_modules
from scheduler import list_scheduler as schedule
from router import route, convert_to_protocol
from placer import left_edge_bind_modules as place

path = Path("paper_graphs")

metric_csv = "metrics.csv"

metric_file = open(metric_csv, "w")

metric_file.write("Graph, Steps, Num Storage Ops, Concurrent Storage Use")

for input_graph in path.glob("*.result"):
    modules = load_modules("modules.json")
    scheduled_ops = schedule(load_graph(input), AVAILABLE_MODULES, max_droplets)
    place(scheduled_ops, modules, list(AVAILABLE_MODULES.keys()))
    routes = route(scheduled_ops, modules)
    protocol = convert_to_protocol(scheduled_ops, modules, routes)

    num_steps = len(protocol)
    storage_ops = [op for op in scheduled_ops if op.type == Type.STORAGE]
    num_storage_ops = len(storage_ops)

    max_mods = 0
    for i in range(num_steps):
        parallel_ops = []
        for op in storage_ops:
            if op.start_time <= i <= op.end_time:
                parallel_ops.append(op)
        max_mods = max(len(parallel_ops, max_mods))  

    metric_file.write(f"{input_graph},{len(protocol)},{num_storage_ops}, {max_mods}")


