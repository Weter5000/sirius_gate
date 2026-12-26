"""Автоматическая проверка и аудит соответствия плагина dynamic_geometry.py
требованиям ТЗ SiriusGate Toolkit.

Запуск:
    python -m unittest test_dynamic_geometry.py -v
или:
    pytest -v test_dynamic_geometry.py
"""

from __future__ import annotations

import ast
import json
import math
import sys
import types
import unittest
from pathlib import Path

# Вне полного репозитория Ephy01/sirius_gate подключаем заглушку контракта TaskFamily
try:
    import app.task_support.family  # noqa: F401
except ModuleNotFoundError:
    for mod_name in ("app", "app.task_support", "app.task_support.family"):
        sys.modules.setdefault(mod_name, types.ModuleType(mod_name))
    fam = sys.modules["app.task_support.family"]
    fam.FamilyCard = lambda **kw: kw
    fam.State = dict
    fam.TaskFamily = lambda **kw: kw

import dynamic_geometry as dg

PLUGIN_PATH = Path(dg.__file__).resolve()
ALLOWED_STDLIB_IMPORTS = {
    "__future__",
    "collections",
    "copy",
    "dataclasses",
    "math",
    "random",
    "re",
    "typing",
    "app.task_support.family",
}
FORBIDDEN_IMPORTS = {
    "os",
    "sys",
    "pathlib",
    "sqlite3",
    "socket",
    "http",
    "urllib",
    "subprocess",
    "requests",
    "shutil",
    "tempfile",
    "pickle",
    "io",
}
ALLOWED_PRIMITIVES = {
    "point",
    "line",
    "polygon",
    "circle",
    "ellipse",
    "sector",
    "arc",
    "text",
}


class TestSiriusGateCompliance(unittest.TestCase):
    """Проверка строгих ограничений ТЗ SiriusGate Toolkit (п. 4 и п. 5)."""

    def test_ast_no_forbidden_imports_io_db_network_or_global_rng(self) -> None:
        source = PLUGIN_PATH.read_text(encoding="utf-8")
        tree = ast.parse(source)

        imported_modules: set[str] = set()
        forbidden_calls: list[str] = []

        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    imported_modules.add(alias.name)
            elif isinstance(node, ast.ImportFrom):
                if node.module:
                    imported_modules.add(node.module)
            elif isinstance(node, ast.Call):
                if isinstance(node.func, ast.Name) and node.func.id in ("open", "eval", "exec", "__import__"):
                    forbidden_calls.append(node.func.id)
                if isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name):
                    if node.func.value.id == "random" and node.func.attr != "Random":
                        forbidden_calls.append(f"random.{node.func.attr}")

        for mod in imported_modules:
            root = mod.split(".")[0]
            self.assertNotIn(root, FORBIDDEN_IMPORTS, f"Запрещённый импорт: {mod}")
            self.assertIn(mod, ALLOWED_STDLIB_IMPORTS, f"Неожиданный импорт: {mod}")

        self.assertEqual(forbidden_calls, [], f"Запрещённые вызовы: {forbidden_calls}")
        # Проверка отсутствия браузерного кода
        self.assertNotIn("<script", source.lower())
        self.assertNotIn("<html", source.lower())
        self.assertNotIn("document.getelementbyid", source.lower())

    def test_plugin_metadata_and_family_contract(self) -> None:
        meta = dg.PLUGIN_META
        for req_key in ("key", "name", "version", "task_version", "author", "description", "toolkit_version"):
            self.assertIn(req_key, meta)
            self.assertTrue(str(meta[req_key]).strip())

        self.assertIsNotNone(dg.FAMILY)
        self.assertEqual(dg.FAMILY["key"], dg.FAMILY_KEY)
        self.assertEqual(dg.FAMILY["version"], dg.TASK_VERSION)
        for fn_name in ("generate", "evaluate", "reference_answer", "ai_context"):
            self.assertTrue(callable(dg.FAMILY[fn_name]))

    def test_all_5_levels_reproducibility_validation_and_reference_eval(self) -> None:
        for lvl in (1, 2, 3, 4, 5):
            for seed in range(1, 51):
                pub1, priv1 = dg.generate_states(seed, lvl, {})
                pub2, priv2 = dg.generate_states(seed, lvl, {})
                # Полная воспроизводимость по (seed, difficulty)
                self.assertEqual(pub1, pub2)
                self.assertEqual(priv1, priv2)

                # JSON-сериализуемость состояний
                json.dumps(pub1, ensure_ascii=False)
                json.dumps(priv1, ensure_ascii=False)

                # Все графические примитивы строго из 8 допустимых в Toolkit
                for prim in pub1["view"]["primitives"]:
                    self.assertIn(prim["primitive"], ALLOWED_PRIMITIVES)

                # Проверка отсутствия утечки скрытых параметров в public и ai_context
                ctx = dg.ai_context(pub1)
                for secret_key in ("perturbations", "reference_commands", "explanation"):
                    self.assertNotIn(secret_key, pub1)
                    self.assertNotIn(secret_key, ctx)
                self.assertIn("Запрещено начинать ответ", ctx["ai_policy"])

                # Эталонный ответ проходит автоматическую проверку evaluate()
                ref_ans, steps = dg.reference_answer(priv1)
                self.assertTrue(len(steps) >= 2)
                ev = dg.evaluate(ref_ans, priv1)
                self.assertTrue(ev["parsed"], f"lvl={lvl}, seed={seed}: {ev}")
                self.assertTrue(ev["correct"], f"lvl={lvl}, seed={seed}: {ev}")
                self.assertEqual(ev["continuous_score"], 1.0)
                self.assertEqual(ev["evidence"], 1)

                # Неверный/пустой ответ отклоняется корректно
                bad = dg.evaluate("/answer check", priv1)
                self.assertTrue(bad["parsed"])
                self.assertFalse(bad["correct"])
                self.assertEqual(bad["continuous_score"], 0.0)
                self.assertEqual(bad["evidence"], -1)


class TestDynamicGeometryFeatures(unittest.TestCase):
    """Проверка всех функциональных требований динамического векторного движка."""

    def test_min_free_dist_and_non_draggable_dependent_points(self) -> None:
        scene = dg.GeometryScene(min_free_dist=0.5)
        a = scene.add_free_point(0.0, 0.0)
        with self.assertRaises(dg.TooCloseError):
            scene.add_free_point(0.2, 0.1)

        b = scene.add_free_point(2.0, 0.0)
        moved, pt = scene.move_free_point(b, 0.0, 0.0)
        self.assertTrue(moved)
        val_a = scene.values[a]
        assert isinstance(val_a, dg.PointVal)
        self.assertGreaterEqual(dg.dist(val_a, pt), 0.5 - 1e-6)

        l_ab = scene.add_line(a, b)
        dep = scene.add_point_on_object(l_ab, 1.0, 0.0)
        with self.assertRaises(dg.InvalidConstructionError):
            scene.move_free_point(dep, 3.0, 3.0)

    def test_circle_radius_two_other_points_and_ngon_as_n_segments(self) -> None:
        scene = dg.GeometryScene()
        o = scene.add_free_point(0.0, 0.0)
        r1 = scene.add_free_point(1.0, 1.0)
        r2 = scene.add_free_point(4.0, 5.0)  # dist = 5
        c = scene.add_circle_cr(o, r1, r2)
        val = scene.values[c]
        assert isinstance(val, dg.CircleVal)
        self.assertAlmostEqual(val.radius, 5.0, places=6)

        scene.move_free_point(r2, 1.0, 3.0)  # dist = 2
        val2 = scene.values[c]
        assert isinstance(val2, dg.CircleVal)
        self.assertAlmostEqual(val2.radius, 2.0, places=6)

        # Треугольник / n-угольник строится строго из n отрезков
        segs = scene.add_polygon_edges([o, r1, r2])
        self.assertEqual(len(segs), 3)
        self.assertTrue(all(scene.nodes[s].kind == "segment_2p" for s in segs))

    def test_cascade_delete_colors_undo_and_system_protection(self) -> None:
        scene = dg.GeometryScene()
        a = scene.add_free_point(0.0, 0.0)
        b = scene.add_free_point(3.0, 0.0)
        c1 = scene.add_circle_cp(a, b)
        c2 = scene.add_circle_cp(b, a)
        inter = scene.add_intersection(c1, c2, branch=0)
        seg = scene.add_segment(a, inter)
        scene.set_color(seg, "#dc2626")
        self.assertEqual(scene.nodes[seg].style.color, "#dc2626")

        removed = scene.delete(c1)
        self.assertEqual(set(removed), {c1, inter, seg})
        self.assertTrue(scene.undo())
        self.assertIn(seg, scene.nodes)

        _, priv = dg.generate_states(7, 1, {})
        with self.assertRaises(dg.ProtectedObjectError):
            dg.apply_action({}, priv, {"type": "delete", "payload": {"obj_id": "A"}})

    def test_partial_hide_and_transparent_mode_on_level5_square(self) -> None:
        pub, priv = dg.generate_states(42, 5, {})
        # В обычном режиме скрытые окружности квадрата и внешние лучи L_AB не видны
        normal_prims = pub["view"]["primitives"]
        self.assertFalse(any(p.get("hidden_part") for p in normal_prims))
        normal_circles = [p for p in normal_prims if p["primitive"] == "circle"]
        self.assertEqual(len(normal_circles), 0)

        # Включаем «Прозрачный режим» — проявляются все скрытые окружности и внешние лучи
        pub_xray, priv_xray, ev_log = dg.apply_action(
            pub, priv, {"type": "toggle_show_hidden", "payload": {"value": True}}
        )
        self.assertEqual(ev_log["action_type"], "toggle_show_hidden")
        xray_prims = pub_xray["view"]["primitives"]
        xray_circles = [p for p in xray_prims if p["primitive"] == "circle"]
        hidden_lines = [p for p in xray_prims if p["primitive"] == "line" and p.get("hidden_part")]
        self.assertGreaterEqual(len(xray_circles), 4)
        self.assertGreaterEqual(len(hidden_lines), 2)

        # Перетаскивание свободной точки A записывается как drag-ход и сохраняет квадрат
        pub_drag, priv_drag, drag_log = dg.apply_action(
            pub_xray, priv_xray,
            {"type": "move_point", "payload": {"point_id": "A", "x": -1.5, "y": -2.0}},
        )
        self.assertTrue(drag_log["is_drag"])
        sc = dg.GeometryScene.from_dict(priv_drag["scene"])
        pts = [sc.values[k] for k in ("A", "B", "C", "D")]
        pa, pb, pc, pd = pts  # type: ignore[misc]
        side = dg.dist(pa, pb)
        self.assertAlmostEqual(dg.dist(pb, pc), side, places=5)
        self.assertAlmostEqual(dg.dist(pc, pd), side, places=5)
        self.assertAlmostEqual(dg.dist(pd, pa), side, places=5)
        self.assertAlmostEqual(dg.dist(pa, pc), side * math.sqrt(2.0), places=5)

    def test_interactive_solve_level1_via_apply_action_and_check(self) -> None:
        pub, priv = dg.generate_states(13, 1, {})
        pub, priv, _ = dg.apply_action(pub, priv, {"type": "add_circle_cp", "payload": {"center_id": "A", "on_circle_id": "B"}})
        c1 = priv["scene"]["nodes"][-1]["id"]
        pub, priv, _ = dg.apply_action(pub, priv, {"type": "add_circle_cp", "payload": {"center_id": "B", "on_circle_id": "A"}})
        c2 = priv["scene"]["nodes"][-1]["id"]
        pub, priv, ev_i = dg.apply_action(pub, priv, {"type": "add_intersect", "payload": {"obj1_id": c1, "obj2_id": c2}})
        i1, i2 = ev_i["details"]["created"]
        pub, priv, ev_l = dg.apply_action(pub, priv, {"type": "add_line", "payload": {"p1_id": i1, "p2_id": i2}})
        line_id = ev_l["details"]["created"][0]
        pub, priv, _ = dg.apply_action(pub, priv, {"type": "add_intersect", "payload": {"obj1_id": line_id, "obj2_id": "S_AB"}})

        res = dg.evaluate("/answer check", priv)
        self.assertTrue(res["parsed"])
        self.assertTrue(res["correct"], res["message"])

    def test_invalid_difficulty_rejected(self) -> None:
        with self.assertRaises(ValueError):
            dg.generate_states(1, 0, {})
        with self.assertRaises(ValueError):
            dg.generate_states(1, 6, {})
        with self.assertRaises(ValueError):
            dg.generate_states(1, True, {})  # type: ignore[arg-type]


if __name__ == "__main__":
    unittest.main()
