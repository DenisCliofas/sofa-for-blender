# SPDX-License-Identifier: GPL-3.0-or-later
from itertools import permutations, product
from math import atan2, cos, pi, sin, tau

import bmesh
import bpy
import numpy as np

from .scene_build import (
    ARM_TAG, BLADE_TAG, CAPSULE_TAG, GRASPER_TAG, JAW_TAG, MELTER_TAG, PLANE_TAG, QUICK_TOOL_TAGS, SPHERE_TAG,
    boundary_triangles, collection_meshes, tet_children,
)


def new_collection(scene, name):
    collection = bpy.data.collections.new(name)
    scene.collection.children.link(collection)
    return collection


def add_selected_body(context):
    source = context.view_layer.objects.active
    if source is None or source.type != "MESH" or not source.select_get(view_layer=context.view_layer):
        raise ValueError("Select a mesh in Object Mode to add it as a body")
    if any(tag in source for tag in QUICK_TOOL_TAGS):
        raise ValueError("Select the render mesh you want to add as a body")

    settings = context.scene.sofablend
    for index, body in enumerate(settings.bodies):
        if body.render_mesh == source or body.simulation_mesh == source:
            settings.active_body = index
            return

    body = settings.bodies.add()
    if "tets" in source:
        body.simulation_mesh = source
    else:
        body.render_mesh = source
        children = [child for child in tet_children(source) if child.name in context.scene.objects]
        if len(children) == 1:
            body.simulation_mesh = children[0]
    settings.active_body = len(settings.bodies) - 1


def add_active_collection(context):
    collection = context.collection
    if collection is None:
        raise ValueError("Select a collection in the Outliner")
    settings = context.scene.sofablend
    for index, body in enumerate(settings.bodies):
        if body.collection == collection:
            settings.active_body = index
            return

    body = settings.bodies.add()
    settings.active_body = len(settings.bodies) - 1
    body.collection = collection
    meshes = collection_meshes(body)
    tets = [mesh for mesh in meshes if "tets" in mesh]
    surfaces = [mesh for mesh in meshes if "tets" not in mesh]
    pairs = [(tet.parent, tet) for tet in tets if tet.parent in surfaces]
    if len(pairs) == 1:
        body.render_mesh, body.simulation_mesh = pairs[0]
    elif not pairs:
        if len(surfaces) == 1:
            body.render_mesh = surfaces[0]
        if len(tets) == 1:
            body.simulation_mesh = tets[0]


def link_tool(scene, location, mesh):
    collection = next((item for item in scene.collection.children if item.get("sofablend_tools")), None)
    if collection is None:
        collection = new_collection(scene, "Quick Tools (SOFA)")
        collection["sofablend_tools"] = True
    obj = bpy.data.objects.new(mesh.name, mesh)
    collection.objects.link(obj)
    obj.location = location
    obj.display_type = "SOLID"
    return obj


def create_sphere(scene, location, radius_metres=0.004, *, melting=False):
    radius = radius_metres / scene.unit_settings.scale_length
    mesh = bpy.data.meshes.new("SOFA Melting Sphere" if melting else "SOFA Sphere")
    geometry = bmesh.new()
    try:
        bmesh.ops.create_uvsphere(geometry, u_segments=32, v_segments=16, radius=radius)
        geometry.to_mesh(mesh)
    finally:
        geometry.free()
    sphere = link_tool(scene, location, mesh)
    sphere[MELTER_TAG if melting else SPHERE_TAG] = radius
    if melting:
        sphere.display_type = "WIRE"
        sphere.color = (1, 0.24, 0.2, 1)
    return sphere


def update_capsule(obj, _context):
    if CAPSULE_TAG not in obj:
        return
    unit = obj[CAPSULE_TAG]
    radius = obj.sofablend_capsule_radius_mm * unit
    half = obj.sofablend_capsule_length_mm * unit * 0.5
    segments, cap_steps = 20, 5
    step_angle = pi / (2 * cap_steps)
    rings = [(radius * cos(step * step_angle), center + radius * sin(step * step_angle))
             for center, steps in ((-half, range(1 - cap_steps, 1)), (half, range(cap_steps)))
             for step in steps]
    vertices = [(r * cos(a * tau / segments), r * sin(a * tau / segments), z)
                for r, z in rings for a in range(segments)]
    bottom, top = len(vertices), len(vertices) + 1
    vertices.extend(((0, 0, -half - radius), (0, 0, half + radius)))
    faces = []
    last = (len(rings) - 1) * segments
    for a in range(segments):
        b = (a + 1) % segments
        faces.extend((offset + a, offset + b, offset + b + segments, offset + a + segments)
                     for offset in range(0, last, segments))
        faces.extend(((bottom, b, a), (top, last + a, last + b)))
    obj.data.clear_geometry()
    obj.data.from_pydata(vertices, [], faces, shade_flat=False)
    obj.data.update()


def create_capsule(scene, location):
    mesh = bpy.data.meshes.new("SOFA Capsule")
    obj = link_tool(scene, location, mesh)
    obj[CAPSULE_TAG] = 0.001 / scene.unit_settings.scale_length
    update_capsule(obj, None)
    return obj


def create_plane(scene, location):
    half = 0.015 / scene.unit_settings.scale_length
    mesh = bpy.data.meshes.new("SOFA Plane")
    mesh.from_pydata([(-half, -half, 0), (half, -half, 0), (half, half, 0), (-half, half, 0),
                      (0, 0, 0), (0, 0, half * 0.3),
                      (-half * 0.07, 0, half * 0.22), (half * 0.07, 0, half * 0.22)],
                     [(4, 5), (5, 6), (5, 7)], [(0, 1, 2, 3)])
    mesh.update()
    obj = link_tool(scene, location, mesh)
    obj[PLANE_TAG] = True
    obj.display_type = "WIRE"
    return obj


def create_blade(scene, location):
    width = 0.012 / scene.unit_settings.scale_length
    mesh = bpy.data.meshes.new("SOFA Blade")
    mesh.from_pydata([
        (-width / 2, 0, 0), (width / 2, 0, 0),
        (width / 3, width / 3, 0), (-width / 3, width / 3, 0),
    ], [], [(0, 1, 2, 3)])
    mesh.update()
    blade = link_tool(scene, location, mesh)
    blade[BLADE_TAG] = width
    blade.color = (1, 0.24, 0.2, 1)
    return blade


def update_grasper(obj, _context):
    if GRASPER_TAG in obj:
        unit = obj[GRASPER_TAG]
        separation = unit * (1.8 if obj.sofablend_grasper_closed else 4)
        for child in obj.children:
            if JAW_TAG in child:
                child.location.x = child[JAW_TAG] * separation
            elif ARM_TAG in child:
                child.rotation_euler.y = child[ARM_TAG] * atan2(separation, 17 * unit)


def box_jaw_mesh(name, unit):
    mesh = bpy.data.meshes.new(name)
    geometry = bmesh.new()
    try:
        bmesh.ops.create_cube(geometry, size=2)
        for vertex in geometry.verts:
            vertex.co.x *= 0.75 * unit
            vertex.co.y *= 1.5 * unit
            vertex.co.z *= 2 * unit
        geometry.to_mesh(mesh)
    finally:
        geometry.free()
    return mesh


def add_grasper_arms(grasper):
    unit = grasper[GRASPER_TAG]
    for jaw in (child for child in grasper.children if JAW_TAG in child):
        name = "Left Grasper Arm" if jaw[JAW_TAG] < 0 else "Right Grasper Arm"
        mesh = bpy.data.meshes.new(name)
        # The origin is the shared rear pivot. The working tip stays near the collision pad.
        vertices = [(x * width * unit, y * depth * unit, z * unit)
                    for z, width, depth in ((0, 1.0, 1.4), (18, 0.75, 1.1))
                    for x, y in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
        mesh.from_pydata(vertices, [], [(3, 2, 1, 0), (4, 5, 6, 7), (0, 1, 5, 4),
                                        (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)])
        mesh.update()
        for material in jaw.data.materials:
            mesh.materials.append(material)
        arm = bpy.data.objects.new(name, mesh)
        grasper.users_collection[0].objects.link(arm)
        arm.parent = grasper
        arm.location.z = -17 * unit
        arm[ARM_TAG] = jaw[JAW_TAG]
        arm.color = jaw.color
        arm.hide_select = True
        bevel = arm.modifiers.new("Softened Edges", "BEVEL")
        bevel.width = 0.18 * unit
        bevel.segments = 2
        jaw.hide_viewport = True
        jaw.hide_render = True
    update_grasper(grasper, None)


def create_grasper(scene, location):
    unit = 0.001 / scene.unit_settings.scale_length
    jaws = [link_tool(scene, (0, 0, 0), box_jaw_mesh(name, unit))
            for name in ("Grasper Left Jaw", "Grasper Right Jaw")]
    collection = jaws[0].users_collection[0]
    grasper = bpy.data.objects.new("SOFA Grasper", None)
    collection.objects.link(grasper)
    grasper[GRASPER_TAG] = unit
    grasper.empty_display_type = "PLAIN_AXES"
    grasper.empty_display_size = grasper[GRASPER_TAG] * 2
    grasper.location = location
    for side, jaw in zip((-1, 1), jaws, strict=True):
        jaw[JAW_TAG] = side
        jaw.parent = grasper
        jaw.hide_select = True
    add_grasper_arms(grasper)
    return grasper


def create_demo(scene, dimensions=(9, 9, 3)):
    scale = scene.unit_settings.scale_length
    grid = np.arange(np.prod(dimensions)).reshape(dimensions)
    spacing = np.array([0.02, 0.02, 0.004]) / (np.asarray(dimensions) - 1)
    vertices = np.indices(dimensions).reshape(3, -1).T * (spacing / scale)
    vertices[:, :2] -= 0.01 / scale
    axes = np.eye(3, dtype=int)
    tets = []
    for corner in product(*(range(size - 1) for size in dimensions)):
        for order in permutations(range(3)):
            locations = np.vstack([corner, corner + axes[list(order)].cumsum(axis=0)])
            tets.append(grid[tuple(locations.T)])
    tets = np.asarray(tets)
    tet_vertices = vertices[tets]
    reverse = np.linalg.det(tet_vertices[:, 1:] - tet_vertices[:, :1]) < 0
    tets[reverse, :2] = tets[reverse, :2][:, ::-1]
    mesh = bpy.data.meshes.new("SOFA Flap")
    mesh.from_pydata(vertices.tolist(), [], boundary_triangles(tets).tolist())
    mesh.update()
    flap = bpy.data.objects.new("SOFA Flap", mesh)
    flap["tets"] = tets.ravel().tolist()
    collection = new_collection(scene, "Flap Demo (SOFA)")
    collection.objects.link(flap)
    for end, name in ((0, "FIX_Left"), (-1, "FIX_Right")):
        flap.vertex_groups.new(name=name).add(grid[end].ravel().tolist(), 1.0, "REPLACE")
    body = scene.sofablend.bodies.add()
    body.collection = collection
    body.cuttable = True
    scene.sofablend.active_body = len(scene.sofablend.bodies) - 1
    sphere = create_sphere(scene, (0, 0, 0.013 / scale))
    return flap, sphere
