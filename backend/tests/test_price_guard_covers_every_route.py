"""Every route that can write a selling price answers to the guard.

Why this file exists
--------------------
`test_selling_price_has_one_writer.py` pins the *write sites* (file + function) and
`test_price_guard_covers_every_writer.py` pins the *behaviour* of the receipt path. Neither one
reads the route table, so a new route that reaches a price-writing helper without the guard passes
both. Measured on main (`796f8eed`): 6 routes could write a selling price and the guard saw 3
(`POST /import/{kind}/apply`, `POST /api/medicines/batches`, `POST /api/medicines`).

What it does
------------
1. Reads the real route table from `app.main.app`. There is no hand-written list of routes here.
2. Builds a call graph from the source under `app/`, resolving a call through the module's own
   imports (`medicines_service.update_medicine`) and through `self.method`, not by bare name.
3. A route "can write a price" when it reaches a function that assigns `.selling_price`,
   `setattr(..., "selling_price", ...)`, `values(selling_price=...)`, or builds a
   Medicine/MedicineBatch with a price that is not a copy of an existing one.
4. Such a route must reach `price_change_guard.apply` / `apply_to_batch` / `check`, or be listed in
   ALLOWED_UNGUARDED with the reason it does not.

A route whose endpoint the analysis cannot see fails the test rather than being skipped. A coverage
guard that skips what it cannot parse is how it stops covering.

WHAT THIS DOES NOT COVER, so the number is not read as if it did
----------------------------------------------------------------
This measures whether a *route* reaches the guard. A write sitting inside a function that reaches the guard
somewhere else is invisible to it: `purchases_service.receive_purchase_order` reaches
`price_change_guard.apply` for the default price at two call sites, so its route counts as guarded, while the
same function still builds a batch with a supplied price and no guard. That write is counted by name in
`test_selling_price_has_one_writer.py` (KNOWN_UNGUARDED) and is issue #2361.

So this file stops a NEW route from being added without the guard. It does not prove that every write inside an
existing function is guarded, and "N of M routes guarded" must never be quoted as "no unguarded price write".
"""
import ast
import pathlib
import unittest

BACKEND = pathlib.Path(__file__).resolve().parent.parent
APP_DIR = BACKEND / "app"

# The only route allowed to write a price without the guard, with the reason. Keyed by
# (method, path) - not by line - so it survives refactoring.
ALLOWED_UNGUARDED = {
    ("POST", "/api/medicines"):
        "first price of a new medicine: there is no old price to move, so the 25% limit has "
        "nothing to compare. This is creation, not a price change.",
}

# A tripwire, not a target: adding a route that can write a price has to change this number, which
# means someone looked at it. Deleting a price writer changes it too, which is also worth a look.
EXPECTED_PRICE_ROUTES = 7

PRICE_COLUMNS = {"selling_price"}
GUARD_MODULE = "app.modules.catalog.price_change_guard"
GUARD_ENTRYPOINTS = {"apply", "apply_to_batch", "check"}


def _module_name(path):
    return path.relative_to(BACKEND).with_suffix("").as_posix().replace("/", ".")


def _walk_functions(body, module, prefix=""):
    for node in body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            yield f"{module}:{prefix}{node.name}", node
            yield from _walk_functions(node.body, module, f"{prefix}{node.name}.")


def _own_nodes(function):
    """Nodes in this function's own body: a nested def is a separate function, not part of this one."""
    stack, out = list(function.body), []
    while stack:
        node = stack.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        out.append(node)
        stack.extend(ast.iter_child_nodes(node))
    return out


class SourceGraph:
    def __init__(self):
        self.modules = {}
        self.functions = {}
        for path in sorted(APP_DIR.rglob("*.py")):
            module = _module_name(path)
            try:
                tree = ast.parse(path.read_text(encoding="utf-8"))
            except SyntaxError:  # pragma: no cover - a syntax error fails the suite elsewhere
                continue
            info = {"imports": {}, "classes": {}}
            for node in tree.body:
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        info["imports"][alias.asname or alias.name.split(".")[0]] = alias.name
                elif isinstance(node, ast.ImportFrom):
                    base = node.module or ""
                    if node.level:
                        parts = module.split(".")
                        base = ".".join(parts[: len(parts) - node.level] + ([node.module] if node.module else []))
                    for alias in node.names:
                        info["imports"][alias.asname or alias.name] = f"{base}.{alias.name}" if base else alias.name
                elif isinstance(node, ast.ClassDef):
                    info["classes"][node.name] = {
                        m.name: f"{module}:{node.name}.{m.name}"
                        for m in node.body if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef))
                    }
            self.modules[module] = info
            for qualname, node in _walk_functions(tree.body, module):
                self.functions[qualname] = node
        self.edges, self.writes, self.new_prices = {}, set(), set()
        for qualname, node in self.functions.items():
            self._analyse(qualname, node)

    def _normalise(self, dotted):
        """`app.x.y.apply` -> `app.x.y:apply`, so a name imported straight from a module matches the graph."""
        if dotted in self.modules:
            return None
        head, _, tail = dotted.rpartition(".")
        return f"{head}:{tail}" if head in self.modules else None

    def _resolve(self, module, call, current_class):
        info = self.modules[module]
        func = call.func
        if isinstance(func, ast.Name):
            name = func.id
            if current_class and name in info["classes"].get(current_class, {}):
                return info["classes"][current_class][name]
            if name in info["imports"]:
                target = info["imports"][name]
                return self._normalise(target) or target
            return f"{module}:{name}"
        if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
            base = func.value.id
            if base == "self" and current_class:
                return info["classes"].get(current_class, {}).get(func.attr)
            if base in info["imports"]:
                target = info["imports"][base]
                if target in self.modules:
                    return f"{target}:{func.attr}"
                return self._normalise(f"{target}.{func.attr}") or f"{target}.{func.attr}"
        return None

    def _analyse(self, qualname, node):
        module = qualname.split(":")[0]
        name = qualname.split(":")[1]
        current_class = name.split(".")[0] if "." in name else None
        out = set()
        for sub in _own_nodes(node):
            if isinstance(sub, ast.Call):
                target = self._resolve(module, sub, current_class)
                if target:
                    out.add(target)
                func = sub.func
                callee = func.id if isinstance(func, ast.Name) else (func.attr if isinstance(func, ast.Attribute) else "")
                if callee == "setattr" and len(sub.args) > 1 and isinstance(sub.args[1], ast.Constant) \
                        and sub.args[1].value in PRICE_COLUMNS:
                    self.writes.add(qualname)
                if callee == "values" and any(kw.arg in PRICE_COLUMNS for kw in sub.keywords):
                    self.writes.add(qualname)
                if callee in ("Medicine", "MedicineBatch"):
                    for kw in sub.keywords:
                        if kw.arg != "selling_price":
                            continue
                        value = kw.value
                        copies = (isinstance(value, ast.Attribute) and value.attr == "selling_price") \
                            or isinstance(value, ast.Subscript)
                        if not copies:
                            self.new_prices.add(qualname)
            if isinstance(sub, ast.Assign):
                for target in sub.targets:
                    if isinstance(target, ast.Attribute) and target.attr in PRICE_COLUMNS:
                        self.writes.add(qualname)
        self.edges[qualname] = out

    def reach(self, start):
        seen, stack = set(), [start]
        while stack:
            qualname = stack.pop()
            if qualname in seen:
                continue
            seen.add(qualname)
            stack.extend(self.edges.get(qualname, ()))
        return seen

    @property
    def guard_entrypoints(self):
        return {q for q in self.functions
                if q.split(":")[0] == GUARD_MODULE and q.split(":")[1] in GUARD_ENTRYPOINTS}

    @property
    def price_writers(self):
        return self.writes | self.new_prices


def _served_routes(routes):
    """Every route the app actually serves, with its endpoint.

    `app.include_router` keeps the included router lazy in current FastAPI (`_IncludedRouter`, with
    `effective_candidates()`), so a plain `app.routes` scan sees 45 entries and two endpoints. This
    walks the tree instead of trusting one shape, and raises rather than dropping a route it does not
    recognise - a coverage guard that skips what it cannot parse is how it stops covering.
    """
    for route in routes:
        children = route.effective_candidates() if hasattr(route, "effective_candidates") else None
        if children is not None:
            yield from _served_routes(children)
        elif hasattr(route, "endpoint") and hasattr(route, "methods") and hasattr(route, "path"):
            yield route
        elif hasattr(route, "path"):
            raise AssertionError(f"route {route.path!r} has no endpoint; the analysis cannot vouch for it")


class PriceGuardCoversEveryRouteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from app.main import app  # imported here so the module stays importable without the app
        cls.routes = sorted(
            {(method, route.path, route.endpoint)
             for route in _served_routes(app.routes)
             for method in route.methods},
            key=lambda r: (r[1], r[0]),
        )
        cls.graph = SourceGraph()

    def test_the_route_table_is_the_real_one(self):
        """If this drops, the rest of the file is measuring a smaller app than the one that ships."""
        self.assertGreater(len(self.routes), 250, f"only {len(self.routes)} routes found")
        paths = {path for _, path, _ in self.routes}
        for expected in ("/api/medicines/{medicine_id}", "/api/purchases/{po_id}/receive",
                         "/api/catalog/import/{kind}/apply"):
            self.assertIn(expected, paths)

    def test_every_price_writing_route_reaches_the_guard(self):
        graph = self.graph
        guard = graph.guard_entrypoints
        self.assertTrue(guard, "no guard entrypoint found in the source graph")
        writers = graph.price_writers
        self.assertTrue(writers, "no price-writing function found in the source graph")

        unguarded, seen_routes = [], set()
        for method, path, endpoint in self.routes:
            if not endpoint.__module__.startswith("app."):
                continue  # framework routes (/docs, /openapi.json): no app code to analyse
            qualname = f"{endpoint.__module__}:{endpoint.__qualname__}"
            self.assertIn(qualname, graph.functions,
                          f"route {method} {path} -> {qualname} is not in the analysed source; "
                          f"the analysis cannot vouch for a route it cannot see")
            reached = graph.reach(qualname)
            if not reached & writers:
                continue
            seen_routes.add((method, path))
            if not reached & guard and (method, path) not in ALLOWED_UNGUARDED:
                unguarded.append(f"{method} {path} -> {endpoint.__qualname__} "
                                 f"reaches {sorted(w.split(':')[-1] for w in reached & writers)}")

        self.assertGreaterEqual(len(seen_routes), 5,
                                "the analysis found almost no price-writing routes; it is not seeing the app")
        self.assertEqual(unguarded, [],
                         "these routes can write a selling price without passing the guard:\n  "
                         + "\n  ".join(unguarded))

    def test_the_price_writing_routes_are_the_expected_set(self):
        graph = self.graph
        guard = graph.guard_entrypoints
        writers = graph.price_writers
        found = set()
        for method, path, endpoint in self.routes:
            if not endpoint.__module__.startswith("app."):
                continue
            reached = graph.reach(f"{endpoint.__module__}:{endpoint.__qualname__}")
            if reached & writers:
                found.add((method, path))
        self.assertEqual(len(found), EXPECTED_PRICE_ROUTES,
                         "the set of routes that can write a selling price changed:\n  "
                         + "\n  ".join(sorted(f"{m} {p}" for m, p in found))
                         + "\nif the new one goes through the guard, bump EXPECTED_PRICE_ROUTES; "
                           "if it does not, it is the defect")
        for key in ALLOWED_UNGUARDED:
            self.assertIn(key, found,
                          f"{key} is allowlisted but no longer writes a price; delete the exception")

    def test_there_is_exactly_one_exception_and_it_carries_a_reason(self):
        """A guard that allows exceptions without counting them eats its own tail."""
        self.assertEqual(len(ALLOWED_UNGUARDED), 1,
                         "a second unguarded price writer is a decision, not an edit: it has to be "
                         "argued for, and then this number changes on purpose")
        for key, reason in ALLOWED_UNGUARDED.items():
            self.assertTrue(reason and reason.strip(), f"{key} is allowlisted with no reason written")
            self.assertGreater(len(reason.split()), 6,
                               f"{key}: the reason has to say why the guard does not apply, not just name it")

    def test_every_allowlisted_route_is_still_unguarded_by_choice_not_by_accident(self):
        """An exception that would pass anyway is stale: the route must really be guard-free."""
        graph = self.graph
        guard = graph.guard_entrypoints
        writers = graph.price_writers
        by_key = {(m, p): e for m, p, e in self.routes}
        for key in ALLOWED_UNGUARDED:
            self.assertIn(key, by_key, f"{key} is allowlisted but no such route exists")
            endpoint = by_key[key]
            reached = graph.reach(f"{endpoint.__module__}:{endpoint.__qualname__}")
            self.assertTrue(reached & writers, f"{key} no longer writes a price")
            self.assertFalse(reached & guard,
                             f"{key} now reaches the guard; the exception is stale, delete it")


if __name__ == "__main__":
    unittest.main()
