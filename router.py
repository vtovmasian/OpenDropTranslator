from api.util import Position, get_frames, path_find, pos_to_reservoir
from api.op import Op
from api.module import Module, ReservoirModule
from api.route import Route

irv = Position.irv


ROUTING_DIAGNOSTICS: dict[str, int | float] = {
    "attempts": 0,
    "path_failures": 0,
    "exit_exhausted": 0,
    "entrance_exhausted": 0,
    "compaction_shifts": 0,
    "compaction_delay_fallbacks": 0,
    "no_go_cells_total": 0,
    "no_go_samples": 0,
}


def _module_cells(mod: Module) -> set[Position]:
    cells = set[Position]()

    for x in range(mod.pos.x, mod.pos.x + mod.width):
        for y in range(mod.pos.y, mod.pos.y + mod.height):
            cells.add(Position(x, y))

    cells.update(mod.get_padding_cells())
    return cells


def _route_halo_cells(pos: Position) -> set[Position]:
    """Return blocked cells around an active route cell using strict IRV exclusion."""
    halo = {
        pos,
        Position(pos.x + 1, pos.y),
        Position(pos.x - 1, pos.y),
        Position(pos.x, pos.y + 1),
        Position(pos.x, pos.y - 1),
        Position(pos.x + 1, pos.y + 1),
        Position(pos.x - 1, pos.y - 1),
        Position(pos.x + 1, pos.y - 1),
        Position(pos.x - 1, pos.y + 1),
    }

    return halo


def get_no_go_cells(
    ops: list[Op],
    mods: list[Module],
    routes: list[tuple[Op, Op, Route]] | None = None,
    tick: int = 0,
) -> dict[Op, set[Position]]:
    """Get all no-go cells on the board at a given tick for the provided operations, modules, and routes."""

    no_go_cells: dict[Op, set[Position]] = dict()
    active_routes_input = routes or []
    active_ops = [op for op in ops if op.start_time <= tick < op.end_time]
    active_routes = [route for route in active_routes_input if route[2].start <= tick < route[2].end]

    for module in mods:
        module_cells = _module_cells(module)
        for op in active_ops:
            no_go_cells.setdefault(op, set()).update(module_cells)
    
    return no_go_cells
    

def get_routes(
    ops: list[Op], mods: list[Module], tick: int, routed_ops: set[Op], all_routes: list[tuple[Op, Op, Route]]
) -> list[tuple[Op, Op, Route]]:
    """Get routes for all operations active at the given tick."""

    routes = list[tuple[Op, Op, Route]]()

    active_ops = [op for op in ops if op.start_time <= tick < op.end_time and op not in routed_ops]
    occupied_cells: dict[Op, set[Position]] = get_no_go_cells(active_ops, mods, all_routes, tick)

    # Find routes for each active operation
    for op in active_ops:
        mod = op.module

        # If already routed, skip
        if op in routed_ops:
            continue

        # Route from each parent to this operation
        for parent in op.parents:
            parent_mod = parent.module

            # If parent and child are on the same module, skip routing
            if parent_mod == mod:
                # print(f"Skipping routing from {parent.id} to {op.id} as both are on the same module {mod.id}.")
                continue

            try:
                ROUTING_DIAGNOSTICS["attempts"] += 1
                no_go = occupied_cells.get(op, set())
                ROUTING_DIAGNOSTICS["no_go_cells_total"] += len(no_go)
                ROUTING_DIAGNOSTICS["no_go_samples"] += 1

                route = get_best_route(parent, op, mods=mods, no_go_cells=no_go, board_size=(16, 8))

                route.start = parent.end_time
                route.end = route.start + len(route.path)
                delay = route.end - op.start_time

                if delay > 0:
                    for other_op in ops:
                        if other_op.start_time >= op.start_time:
                            other_op.delay(delay, propagate=False)
                elif delay < 0:
                    for _ in range(0, -delay):
                        route.stall(0)
                route.end = route.start + len(route.path)
                routes.append((op, parent, route))

                parent.module.used_exits.setdefault(route.start, set()).add(route.src)
                op.module.used_entrances.setdefault(route.end, set()).add(route.dst)
                # print(f"Successfully routed from {parent.id} of type {parent.type} to {op.id} of type {op.type}")
                routed_ops.add(op)
            except ValueError as e:
                if "No available exits" in str(e):
                    ROUTING_DIAGNOSTICS["exit_exhausted"] += 1
                if "No available entrances" in str(e):
                    ROUTING_DIAGNOSTICS["entrance_exhausted"] += 1
                print(f"Failed to route from {parent.id} to {op.id}: {e}")
                print(f"Parent module: {parent_mod}, Child module: {mod}")
                raise e
            except RuntimeError as e:
                ROUTING_DIAGNOSTICS["path_failures"] += 1
                print(f"Failed to route from {parent.id} to {op.id}: {e}")
                print(f"Parent module: {parent_mod}, Child module: {mod}")
                raise e

    return routes


def _route_pos_at_tick(route: Route, tick: int) -> Position | None:
    idx = tick - route.start
    if 0 <= idx < len(route.path):
        return route.path[idx]
    return None


def all_tick_IRV(route: Route, compact_route: Route, tick: int) -> bool:
    """Check IRV at a specific absolute tick between two routes."""
    if route.end <= compact_route.start or route.start >= compact_route.end:
        return False

    r_pos = _route_pos_at_tick(route, tick)
    cr_pos = _route_pos_at_tick(compact_route, tick)
    if r_pos is None or cr_pos is None:
        return False

    r_pos_prev = _route_pos_at_tick(route, tick - 1)
    cr_pos_prev = _route_pos_at_tick(compact_route, tick - 1)
    r_pos_next = _route_pos_at_tick(route, tick + 1)
    cr_pos_next = _route_pos_at_tick(compact_route, tick + 1)

    return (
        irv(r_pos, cr_pos_prev)
        or irv(r_pos, cr_pos_next)
        or irv(r_pos_prev, cr_pos)
        or irv(r_pos_next, cr_pos)
        or irv(r_pos, cr_pos)
        or irv(r_pos_prev, cr_pos_prev)
        or irv(r_pos_next, cr_pos_next)
    )


def compact_routes(routes: list[tuple[Op, Op, Route]], ops: list[Op], tick: int) -> None:
    """Resolve route conflicts using strict IRV checks by shifting start times."""
    compacted_routes = list[Route]()

    for child, _, route in routes:
        max_shifts = 256
        shifts = 0

        while True:
            conflict_found = False

            for abs_tick in range(route.start, route.end):
                for other_route in compacted_routes:
                    if all_tick_IRV(route, other_route, abs_tick):
                        route.start += 1
                        route.end += 1
                        shifts += 1
                        ROUTING_DIAGNOSTICS["compaction_shifts"] += 1
                        conflict_found = True
                        break
                if conflict_found:
                    break

            if not conflict_found:
                break

            if shifts >= max_shifts:
                for op in ops:
                    if op.start_time >= child.start_time:
                        op.delay(1, propagate=False)
                route.start += 1
                route.end += 1
                ROUTING_DIAGNOSTICS["compaction_delay_fallbacks"] += 1
                shifts = 0

        compacted_routes.append(route)


def route(ops: list[Op], mods: list[Module]) -> list[tuple[Op, Op, Route]]:
    """Routes droplets between operations based on their module assignments."""

    results = list[tuple[Op, Op, Route]]()

    # Ensure ops are sorted by start time
    ops_sorted: list[Op] = sorted(ops, key=lambda o: o.start_time)

    routed_ops = set[Op]()

    tick = 0
    while ops_sorted:
        ops_and_routes = get_routes(ops_sorted, mods, tick, routed_ops=routed_ops, all_routes=results)

        try:
            compact_routes(ops_and_routes, ops, tick)
        except RuntimeError as e:
            print(f"Error during route compaction at tick {tick}: {e}")
            print("Current routes:")
            for r in ops_and_routes:
                print(f"Route from {r[1].id} to {r[0].id} with path {[str(p) for p in r[2].path]}")
            raise e

        results.extend(ops_and_routes)
        routed_ops.update([r[1] for r in ops_and_routes])
        routed_ops.update([r[0] for r in ops_and_routes])

        tick += 1
        for op in ops_sorted[:]:
            if op.end_time <= tick:
                ops_sorted.remove(op)

    if ROUTING_DIAGNOSTICS["no_go_samples"] > 0:
        avg_no_go = ROUTING_DIAGNOSTICS["no_go_cells_total"] / ROUTING_DIAGNOSTICS["no_go_samples"]
    else:
        avg_no_go = 0.0
    return results


def convert_to_protocol(ops: list[Op], mods: list[Module], routes: list[tuple[Op, Op, Route]]) -> list[set[Position]]:
    """Convert scheduled operations and routes to a frame-based protocol."""

    max_tick = max(op.end_time for op in ops)

    protocol = [set[Position]() for _ in range(max_tick + 1)]

    i = 0

    while i <= max_tick:
        # For each tick, determine which operations are active and which routes are active
        active_ops = [op for op in ops if op.start_time <= i < op.end_time]
        active_routes = [route for route in routes if route[2].start <= i < route[2].end]

        # print(f"Tick {i}")
        # print(f"Active operations: {[op.id for op in active_ops]}")
        # print(f"Active routes: [" + ", ".join(f"{r[1].id}->{r[0].id}" for r in active_routes) + "]")
        # print("----")

        active_ops = [op for op in ops if op.start_time <= i < op.end_time]

        for child, parent, route in active_routes:
            droplet_arrival = route.end
            delta_t = child.start_time - droplet_arrival
            if delta_t > 0:
                for _ in range(0, delta_t):
                    route.stall(0)
                child.module.used_entrances.setdefault(child.start_time, set()).add(route.dst)

        for active_op in active_ops:
            # Convert active operations to protocol frames
            module = active_op.module
            protocol[i].update(module.animation(i, active_op.start_time, active_op.end_time))

        for _, parent, route in active_routes:
            # Convert active routes to protocol frames
            path_idx = i - route.start
            protocol[i].add(route.path[path_idx])

        for mod in mods:
            active_mod_ops = [op for op in active_ops if op.module == mod]
            if isinstance(mod, ReservoirModule) and not active_mod_ops:
                reservoir = pos_to_reservoir(mod.pos)
                active_animation = get_frames(f"animations/{reservoir}_active.json")
                protocol[i].update(active_animation[0])

        # Convert positions to board representation
        # board = [["0" for _ in range(16)] for _ in range(8)]
        # for pos in protocol[i]:
        #    board[pos.y][pos.x] = "1"

        # Print board as string representation
        # print(f"Frame {i}:")
        # for row in board:
        #    print("".join(row))

        i += 1
        max_tick = max([op.end_time for op in ops])

    return protocol

def get_best_route(parent: Op, child: Op, mods: list[Module], no_go_cells: set[Position], board_size: tuple[int, int] = (16, 8)) -> Route:
    """Pick the best feasible dedicated exit->entrance pair by actual path length."""
    src_tick = parent.end_time
    dst_tick = child.start_time

    available_exits = set(parent.module.exits) - parent.module.used_exits.get(src_tick, set())
    available_entrances = set(child.module.entrances) - child.module.used_entrances.get(dst_tick, set())

    if not available_exits and not available_entrances:
        raise ValueError(
            f"No available exits for parent {parent.id} at tick {src_tick} and no available entrances for child {child.id} at tick {dst_tick}."
        )
    if not available_exits:
        raise ValueError(f"No available exits for parent {parent.id} at tick {src_tick}.")
    if not available_entrances:
        raise ValueError(f"No available entrances for child {child.id} at tick {dst_tick}.")

    best_route: Route | None = None
    best_len: int | None = None
    best_manhattan: int | None = None

    for src in available_exits:
        for dst in available_entrances:
            try:
                path = path_find(
                    src=src,
                    dst=dst,
                    no_go_cells=no_go_cells - {src} - {dst},
                    board_size=board_size,
                )
            except RuntimeError:
                #print(f"No path found from {src} to {dst} for routing from parent {parent.id} to child {child.id}.")
                #route = Route(src, dst, [])
                #route.print_route(no_go_cells=no_go_cells, modules=mods)
                continue

            path_len = len(path)
            manhattan = src.manhattan_distance(dst)
            if (
                best_route is None
                or path_len < best_len
                or (path_len == best_len and manhattan < best_manhattan)
            ):
                best_route = Route(src, dst, path)
                best_len = path_len
                best_manhattan = manhattan

    if best_route is None:
        raise RuntimeError(
            f"No feasible path between dedicated ports for parent {parent.id} and child {child.id}."
        )

    return best_route