# SPDX-License-Identifier: GPL-3.0-or-later
from collections import defaultdict
from dataclasses import dataclass

import numpy as np

from .frames import object_to_sofa, sofa_to_object
from .runtime import meshrefinement_path
from .scene_build import (
    BLADE_TAG, GRASPER_TAG, JAW_TAG, MELTER_TAG, SPHERE_TAG, mesh_coordinates, sphere_center, sphere_radius,
    world_matrix,
)


def strip_triangles(start, end):
    return [[start[0], start[1], end[1]], [start[0], end[1], end[0]]]


@dataclass
class Grip:
    body: int
    indices: np.ndarray
    coordinates: np.ndarray


TRANSFORM_CHANNELS = (
    "location", "rotation_euler", "rotation_quaternion", "rotation_axis_angle", "scale",
    "delta_location", "delta_rotation_euler", "delta_rotation_quaternion", "delta_scale",
)


class Interaction:
    def __init__(self, scene, spec, outputs):
        self.scale = scene.unit_settings.scale_length
        self.drag = None
        self.drag_point = None
        self.pins = []
        self.probe = None
        self.cuts = []
        self.refined_cuts = []
        self.previous_blades = {}
        self.cutters = {obj: (obj.rotation_mode, {name: tuple(getattr(obj, name))
                                                 for name in TRANSFORM_CHANNELS},
                              obj.sofablend_cutter_enabled)
                        for obj in scene.objects if BLADE_TAG in obj or MELTER_TAG in obj}
        self.graspers = {
            obj: (
                obj.rotation_mode,
                {name: tuple(getattr(obj, name)) for name in TRANSFORM_CHANNELS},
                obj.sofablend_grasper_closed,
            )
            for obj in scene.objects if GRASPER_TAG in obj
        }
        self.jaws = {}
        for obj in self.graspers:
            jaws = sorted((child for child in obj.children if JAW_TAG in child), key=lambda jaw: jaw[JAW_TAG])
            if len(jaws) != 2 or any(jaw.name not in scene.objects for jaw in jaws):
                raise ValueError(f"{obj.name} needs both jaws in the current scene")
            self.jaws[obj] = jaws
        self.clamps = {}
        self.positions = []
        self.free = []
        self.graspable = []
        self.fixed = []
        self.surface = []
        self.output_spans = []
        self.body_outputs = []
        self.pick_objects = {}
        self.colliding = set()
        self.cuttable = set()
        vertex_offset = output_offset = 0
        for index, body in enumerate(spec["bodies"]):
            vertices = np.asarray(body["vertices"], dtype=float)
            free = np.setdiff1d(np.arange(len(vertices)), body["fixed"]) if body["graspable"] else np.empty(0, dtype=int)
            self.positions.append(vertices)
            self.free.append(free)
            self.graspable.append(body["graspable"])
            self.fixed.append(body["fixed"])
            self.surface.append(np.intersect1d(free, np.unique(body["boundary"])))
            self.output_spans.append(slice(vertex_offset, vertex_offset + len(vertices)))
            render_count = len(body["render_vertices"])
            self.body_outputs.append(outputs[output_offset:output_offset + 1 + bool(render_count)])
            self.pick_objects[outputs[output_offset].obj] = index
            if render_count:
                self.pick_objects[outputs[output_offset + 1].obj] = index
            if body["collision"]:
                self.colliding.add(index)
            if body["cuttable"]:
                self.cuttable.add(index)
            vertex_offset += len(vertices) + render_count
            output_offset += 1 + bool(render_count)

    def update_positions(self, positions, added):
        self.positions = [positions[span] for span in self.output_spans]
        for entry in added:
            index, ids = entry["body"], entry["indices"]
            original = self.positions[index]
            expanded = np.zeros((max(ids) + 1, 3), dtype=original.dtype)
            expanded[:len(original)] = original
            expanded[ids] = entry["positions"]
            self.positions[index] = expanded

    def queue_cut(self, body, stroke, *, refined=False):
        if body not in self.cuttable or len(stroke) < 2:
            return
        if refined:
            points = np.asarray(stroke, dtype=float)
            rays = points[:, 1] - points[:, 0]
            direction = rays.mean(axis=0)
            depth = np.linalg.norm(direction)
            if depth == 0:
                return
            direction /= depth
            surface = points[:, 0]
            offsets = surface @ direction
            ends = surface[[0, -1]] + (offsets.min() - offsets[[0, -1]])[:, None] * direction
            if np.linalg.norm(ends[1] - ends[0]) > 1e-8:
                self.refined_cuts.append({"body": body, "plane": [*ends.tolist(), direction.tolist(), float(depth)],
                                          "plugin": meshrefinement_path()})
            return
        triangles = [triangle for start, end in zip(stroke, stroke[1:]) for triangle in strip_triangles(start, end)]
        self.cuts.append({"body": body, "triangles": triangles})

    def update_surface(self, body, vertices, boundary):
        if self.graspable[body]:
            self.free[body] = np.setdiff1d(vertices, self.fixed[body])
        self.surface[body] = np.intersect1d(self.free[body], np.unique(boundary))

    def grab(self, body, point, radius):
        candidates = self.surface[body]
        positions = self.positions[body][candidates]
        within = np.linalg.norm(positions - point, axis=1) <= radius
        if not within.any():
            return False
        self.drag_point = np.asarray(point, dtype=float)
        self.drag = Grip(body, candidates[within], positions[within] - self.drag_point)
        return True

    def move_grab(self, point):
        self.drag_point = np.asarray(point, dtype=float)

    def release_grab(self, *, pin=False):
        if pin and self.drag is not None:
            self.pins.append(Grip(self.drag.body, self.drag.indices, self.drag.coordinates + self.drag_point))
        self.drag = None

    def capture_clamp(self, grasper, jaws):
        if all(SPHERE_TAG not in jaw for jaw in jaws):
            return self.capture_box_clamp(grasper, jaws)
        start, end = (np.asarray(sphere_center(jaw, self.scale)) for jaw in jaws)
        length = np.linalg.norm(end - start)
        if length <= 0:
            return []
        axis = (end - start) / length
        midpoint = (start + end) * 0.5
        width = min(sphere_radius(jaw, self.scale) for jaw in jaws)
        matrix = world_matrix(grasper)
        grips = []
        for body, candidates in enumerate(self.free):
            positions = self.positions[body][candidates]
            relative = positions - midpoint
            along = relative @ axis
            radial = relative - along[:, None] * axis
            within = (np.abs(along) <= length / 2) & (np.linalg.norm(radial, axis=1) <= width)
            if within.any():
                grips.append(Grip(body, candidates[within], sofa_to_object(positions[within], matrix, self.scale)))
        return grips

    def capture_box_clamp(self, grasper, jaws):
        matrix = world_matrix(grasper)
        inverse = matrix.inverted_safe()
        boxes = [object_to_sofa(mesh_coordinates(jaw.data), inverse @ world_matrix(jaw), 1.0) for jaw in jaws]
        lower = np.maximum(boxes[0].min(axis=0), boxes[1].min(axis=0))
        upper = np.minimum(boxes[0].max(axis=0), boxes[1].max(axis=0))
        lower[0], upper[0] = sorted(box[:, 0].mean() for box in boxes)
        grips = []
        for body, candidates in enumerate(self.free):
            local = sofa_to_object(self.positions[body][candidates], matrix, self.scale)
            within = ((local >= lower) & (local <= upper)).all(axis=1)
            if within.any():
                grips.append(Grip(body, candidates[within], local[within]))
        return grips

    def commands(self, stiffness):
        active = []
        for obj, jaws in self.jaws.items():
            if not obj.sofablend_grasper_closed:
                self.clamps.pop(obj, None)
                continue
            if obj not in self.clamps:
                self.clamps[obj] = self.capture_clamp(obj, jaws)
            for grip in self.clamps[obj]:
                world = object_to_sofa(grip.coordinates, world_matrix(obj), self.scale)
                active.append(Grip(grip.body, grip.indices, world))
        if self.drag is not None:
            active.append(Grip(self.drag.body, self.drag.indices, self.drag.coordinates + self.drag_point))
        by_body = defaultdict(list)
        for grip in (*active, *reversed(self.pins)):
            by_body[grip.body].append(grip)
        holds = []
        for body, grips in by_body.items():
            indices, first = np.unique(np.concatenate([grip.indices for grip in grips]), return_index=True)
            targets = np.concatenate([grip.coordinates for grip in grips])[first]
            holds.append({"body": body, "indices": indices.tolist(), "targets": targets.tolist()})
        cuts, self.cuts = self.cuts, []
        refined, self.refined_cuts = self.refined_cuts, []
        melts = []
        for obj in self.cutters:
            if not obj.sofablend_cutter_enabled:
                self.previous_blades.pop(obj, None)
                continue
            if MELTER_TAG in obj:
                melts.append({"center": sphere_center(obj, self.scale), "radius": sphere_radius(obj, self.scale)})
            else:
                half_width = obj[BLADE_TAG] * 0.5
                edge = object_to_sofa(np.array([[-half_width, 0, 0], [half_width, 0, 0]]),
                                      world_matrix(obj), self.scale).tolist()
                previous = self.previous_blades.get(obj)
                self.previous_blades[obj] = edge
                if previous is not None and previous != edge:
                    cuts.append({"body": None, "triangles": strip_triangles(previous, edge)})
        return {"holds": holds, "stiffness": stiffness, "probe": self.probe, "cuts": cuts, "melts": melts,
                "refined_cuts": refined}
