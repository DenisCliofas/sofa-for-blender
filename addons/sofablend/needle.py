# SPDX-License-Identifier: GPL-3.0-or-later
from dataclasses import dataclass
from math import ceil, cos, pi, sin, tau

import bpy
import gpu
from gpu_extras.batch import batch_for_shader
import numpy as np

from .frames import object_to_sofa
from .scene_build import NEEDLE_TAG, world_matrix
from .tools import link_tool


@dataclass(frozen=True)
class NeedleShape:
    radius: float
    length: float
    curve: float

    @classmethod
    def from_object(cls, obj):
        unit = obj[NEEDLE_TAG]
        curve = obj.sofablend_needle_curve_radius_mm if obj.sofablend_needle_shape == "CURVED" else 0
        return cls(obj.sofablend_needle_radius_mm * unit, obj.sofablend_needle_length_mm * unit, curve * unit)

    def sections(self, start=0, *, resolution=pi / 24):
        count = max(1, ceil((self.length - start) / self.curve / resolution)) if self.curve else 1
        distance = np.linspace(start, self.length, count + 1)
        points = np.zeros((len(distance), 3))
        if not self.curve:
            points[:, 2] = distance
            return points, np.zeros_like(distance)
        angles = distance / self.curve
        points[:, 0] = self.curve * (1 - np.cos(angles))
        points[:, 2] = self.curve * np.sin(angles)
        return points, angles


def update_needle(obj, _context):
    if NEEDLE_TAG not in obj:
        return
    if obj.sofablend_needle_shape == "CURVED":
        minimum = 1.05 * obj.sofablend_needle_radius_mm
        if obj.sofablend_needle_curve_radius_mm < minimum:
            obj.sofablend_needle_curve_radius_mm = minimum * 1.001
            return
        maximum = 1.75 * pi * obj.sofablend_needle_curve_radius_mm
        if obj.sofablend_needle_length_mm > maximum:
            obj.sofablend_needle_length_mm = maximum * 0.999
            return
    shape = NeedleShape.from_object(obj)
    taper = min(shape.radius * 3, shape.length * 0.5)
    rings, angles = shape.sections(taper)
    segments = 16
    circle = [(shape.radius * cos(a * tau / segments), shape.radius * sin(a * tau / segments))
              for a in range(segments)]
    vertices = [(point[0] + x * cos(angle), y, point[2] - x * sin(angle))
                for point, angle in zip(rings, angles, strict=True) for x, y in circle]
    tip = len(vertices)
    vertices.append((0, 0, 0))
    faces = []
    for a in range(segments):
        b = (a + 1) % segments
        faces.append((tip, b, a))
        faces.extend((offset + a, offset + b, offset + b + segments, offset + a + segments)
                     for offset in range(0, tip - segments, segments))
    faces.append(tuple(range(tip - segments, tip)))
    obj.data.clear_geometry()
    obj.data.from_pydata(vertices, [], faces, shade_flat=False)
    obj.data.polygons[-1].use_smooth = False
    obj.data.update()


def create_needle(scene, location):
    obj = link_tool(scene, location, bpy.data.meshes.new("SOFA Needle"))
    obj[NEEDLE_TAG] = 0.001 / scene.unit_settings.scale_length
    update_needle(obj, None)
    return obj


def crossings(start, end, vertices, faces, tip_axis, cosine):
    motion = end - start
    length = np.linalg.norm(motion)
    direction = motion / length
    triangles = vertices[faces]
    lower, upper = np.minimum(start, end), np.maximum(start, end)
    hits = ((triangles.max(axis=1) >= lower) & (triangles.min(axis=1) <= upper)).all(axis=1)
    faces, triangles = faces[hits], triangles[hits]
    a, b = triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0]
    normal = np.cross(a, b)
    signed = normal @ direction
    forward = np.abs(normal @ tip_axis) >= cosine * np.linalg.norm(normal, axis=1)
    valid = forward & (np.abs(signed) > 1e-18)
    faces, triangles, a, b, signed = faces[valid], triangles[valid], a[valid], b[valid], signed[valid]
    delta = start - triangles[:, 0]
    p = np.cross(direction, b)
    q = np.cross(delta, a)
    u = np.einsum("ij,ij->i", delta, p) / -signed
    v = (q @ direction) / -signed
    along = np.einsum("ij,ij->i", b, q) / -signed
    hit_ids = np.flatnonzero((u >= -1e-8) & (v >= -1e-8) & (u + v <= 1 + 1e-8)
                             & (along > 1e-8) & (along <= length + 1e-8))
    previous = -np.inf
    for index in hit_ids[np.argsort(along[hit_ids])]:
        if along[index] - previous > 1e-7:
            weights = np.clip([1 - u[index] - v[index], u[index], v[index]], 0, 1)
            yield faces[index], weights / weights.sum(), signed[index] < 0
            previous = along[index]


@dataclass
class Puncture:
    body: int
    vertices: np.ndarray
    weights: np.ndarray
    entering: bool

    def position(self, positions):
        return self.weights @ positions[self.body][self.vertices]


class NeedleInteraction:
    def __init__(self, scene, bodies, scale):
        self.scene = scene
        self.scale = scale
        self.targets = {index: (np.asarray(body["boundary"], dtype=int).reshape(-1, 3),
                               body["puncture_cosine"], body["puncture_stiffness"], set(body["fixed"]))
                        for index, body in enumerate(bodies) if body["puncturable"]}
        self.needles = {obj: NeedleShape.from_object(obj) for obj in scene.objects if NEEDLE_TAG in obj}
        self.centerlines = {obj: shape.sections()[0] for obj, shape in self.needles.items()}
        self.previous = {obj: np.asarray(world_matrix(obj).translation) * scale for obj in self.needles}
        self.punctures = {obj: [] for obj in self.needles}
        self.stitches = {}
        self.positions = []
        self.handler = None

    def advance_stitches(self, dt):
        complete = []
        for obj, plan in self.stitches.items():
            plan.advance(obj, dt, self.scale)
            if plan.finished:
                complete.append(obj)
        for obj in complete:
            del self.stitches[obj]
        return complete

    def update_topology(self, body, boundary):
        if body in self.targets:
            _, cosine, stiffness, fixed = self.targets[body]
            self.targets[body] = (boundary, cosine, stiffness, fixed)
            for obj, points in self.punctures.items():
                self.punctures[obj] = [point for point in points if point.body != body]

    def commands(self, positions):
        by_body = {}
        for obj, shape in self.needles.items():
            matrix = world_matrix(obj)
            shaft = object_to_sofa(self.centerlines[obj], matrix, self.scale)
            tip = shaft[0]
            previous, self.previous[obj] = self.previous[obj], tip
            tangent = np.asarray(matrix)[:3, 2]
            tangent_length = np.linalg.norm(tangent)
            segments = np.diff(shaft, axis=0)
            squared_lengths = np.einsum("ij,ij->i", segments, segments)
            if tangent_length < 1e-8 or np.any(squared_lengths < 1e-16):
                self.punctures[obj].clear()
                continue
            axis = tangent / tangent_length
            radius = shape.radius * self.scale * tangent_length
            motion = tip - previous
            points = self.punctures[obj]
            if motion @ -axis > max(1e-8, np.linalg.norm(motion) * 0.5):
                for body, (faces, cosine, _, fixed) in self.targets.items():
                    for vertices, weights, entering in crossings(previous, tip, positions[body], faces, -axis, cosine):
                        point = Puncture(body, vertices, weights, entering)
                        location = point.position(positions)
                        if any(v not in fixed and w > 1e-6 for v, w in zip(vertices, weights, strict=True)) and not any(
                            existing.body == body and np.linalg.norm(existing.position(positions) - location) < radius / 3
                            for existing in points
                        ):
                            points.append(point)
            active = []
            for puncture in points:
                location = puncture.position(positions)
                fractions = np.einsum("ij,ij->i", location - shaft[:-1], segments) / squared_lengths
                offsets = shaft[:-1] + np.clip(fractions, 0, 1)[:, None] * segments - location
                nearest = np.argmin(np.linalg.norm(offsets, axis=1))
                fraction = fractions[nearest]
                excess = max(-fraction if nearest == 0 else 0,
                             fraction - 1 if nearest == len(segments) - 1 else 0)
                radial = shaft[nearest] + fraction * segments[nearest] - location if excess > 0 else offsets[nearest]
                if excess * np.sqrt(squared_lengths[nearest]) > radius or np.linalg.norm(radial) > 0.004:
                    continue
                active.append(puncture)
                _, _, stiffness, fixed = self.targets[puncture.body]
                targets = by_body.setdefault(puncture.body, {})
                for index, weight in zip(puncture.vertices, puncture.weights, strict=True):
                    if index in fixed or weight <= 1e-6:
                        continue
                    strength = float(weight * stiffness)
                    offset, total = targets.get(index, (0, 0))
                    targets[index] = (offset + radial * strength, total + strength)
            self.punctures[obj] = active

        holds = []
        for body, targets in by_body.items():
            if targets:
                holds.append({"body": body, "indices": [int(index) for index in targets],
                              "targets": [(positions[body][index] + offset / strength).tolist()
                                          for index, (offset, strength) in targets.items()],
                              "stiffness": [strength for _, strength in targets.values()]})
        return holds

    def start_overlay(self):
        if self.needles and self.targets:
            self.handler = bpy.types.SpaceView3D.draw_handler_add(self.draw, (), "WINDOW", "POST_VIEW")

    def close_overlay(self):
        if self.handler is not None:
            bpy.types.SpaceView3D.draw_handler_remove(self.handler, "WINDOW")
            self.handler = None

    def draw(self):
        if bpy.context.scene != self.scene or self.scene.sofablend.tab != "DEBUG" or not self.positions:
            return
        shader = gpu.shader.from_builtin("UNIFORM_COLOR")
        points = [point for group in self.punctures.values() for point in group]
        gpu.state.point_size_set(8)
        try:
            for entering, color in ((True, (1, 0.7, 0.15, 1)), (False, (0.2, 0.75, 1, 1))):
                vertices = [point.position(self.positions) / self.scale for point in points if point.entering == entering]
                if vertices:
                    shader.bind()
                    shader.uniform_float("color", color)
                    batch_for_shader(shader, "POINTS", {"pos": vertices}).draw(shader)
        finally:
            gpu.state.point_size_set(1)
