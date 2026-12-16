# SPDX-License-Identifier: GPL-3.0-or-later
import bpy
import numpy as np

REST_GENERATED = "sofa_rest_generated"
REST_OBJECT = "sofa_rest_object"
TEXTURE_BOUND = "sofa_texture_bound"
GROUP_KEY = "sofablend_rest_texture"

PROCEDURAL_TEXTURES = {
    "TEX_BRICK", "TEX_CHECKER", "TEX_GABOR", "TEX_GRADIENT", "TEX_MAGIC",
    "TEX_NOISE", "TEX_VORONOI", "TEX_WAVE",
}


def write_attribute(mesh, name, values, *, domain="POINT", data_type="FLOAT_VECTOR"):
    attribute = mesh.attributes.get(name) or mesh.attributes.new(name=name, type=data_type, domain=domain)
    field = "value" if data_type == "FLOAT" else "vector"
    attribute.data.foreach_set(field, np.ascontiguousarray(values, dtype=np.float32).ravel())


def texture_space(mesh):
    center = np.asarray(mesh.texspace_location, dtype=float)
    size = np.asarray(mesh.texspace_size, dtype=float).copy()
    return center, np.where(size != 0, size, 1.0)


def write_texture_coordinates(mesh, local_rest, space):
    center, size = space
    write_attribute(mesh, REST_OBJECT, local_rest)
    write_attribute(mesh, REST_GENERATED, (local_rest - center) / (2 * size) + 0.5)
    write_attribute(mesh, TEXTURE_BOUND, np.ones(len(local_rest)), data_type="FLOAT")


def release_texture_coordinates(mesh):
    mask = mesh.attributes.get(TEXTURE_BOUND)
    if mask is not None and mesh.is_editable:
        mask.data.foreach_set("value", np.zeros(len(mask.data), dtype=np.float32))
        mesh.update()


def coordinate_group(attribute, label):
    for group in bpy.data.node_groups:
        if group.get(GROUP_KEY) == attribute:
            return group
    group = bpy.data.node_groups.new(f"SOFA Rest {label}", "ShaderNodeTree")
    group[GROUP_KEY] = attribute
    group.interface.new_socket(name="Original", in_out="INPUT", socket_type="NodeSocketVector")
    group.interface.new_socket(name="Vector", in_out="OUTPUT", socket_type="NodeSocketVector")
    source = group.nodes.new("NodeGroupInput")
    source.location = (-280, 100)
    result = group.nodes.new("NodeGroupOutput")
    result.location = (250, 100)
    rest = group.nodes.new("ShaderNodeAttribute")
    rest.attribute_name = attribute
    rest.location = (-280, -80)
    present = group.nodes.new("ShaderNodeAttribute")
    present.attribute_name = TEXTURE_BOUND
    present.location = (-280, -320)
    mix = group.nodes.new("ShaderNodeMix")
    mix.data_type = "VECTOR"
    group.links.new(present.outputs["Fac"], mix.inputs[0])
    group.links.new(source.outputs["Original"], mix.inputs[4])
    group.links.new(rest.outputs["Vector"], mix.inputs[5])
    group.links.new(mix.outputs[1], result.inputs["Vector"])
    return group


def is_coordinate_group(node):
    return node.type == "GROUP" and node.node_tree is not None and GROUP_KEY in node.node_tree


def connect_rest_projection(tree, source, destinations, attribute, label):
    projection = next((link.to_node for link in source.links if is_coordinate_group(link.to_node)
                       and link.to_node.node_tree.get(GROUP_KEY) == attribute), None)
    if projection is None:
        projection = tree.nodes.new("ShaderNodeGroup")
        projection.node_tree = coordinate_group(attribute, label)
        x, y = source.node.location
        projection.location = (x + source.node.width + 45, y - (60 if source.name == "Generated" else 220))
        tree.links.new(source, projection.inputs["Original"])
    for destination in destinations:
        tree.links.new(projection.outputs["Vector"], destination)


def anchor_materials(materials):
    pending = [material.node_tree for material in set(materials)
               if material is not None and material.node_tree is not None]
    visited = set()
    while pending:
        tree = pending.pop()
        if tree in visited or not tree.is_editable:
            continue
        visited.add(tree)
        unconnected = []
        for node in list(tree.nodes):
            if node.type == "GROUP" and node.node_tree is not None and not is_coordinate_group(node):
                pending.append(node.node_tree)
            elif node.type == "TEX_COORD" and not node.from_instancer:
                sources = [("Generated", REST_GENERATED)]
                if node.object is None:
                    sources.append(("Object", REST_OBJECT))
                for label, attribute in sources:
                    source = node.outputs[label]
                    destinations = [link.to_socket for link in source.links if not is_coordinate_group(link.to_node)]
                    if destinations:
                        connect_rest_projection(tree, source, destinations, attribute, label)
            elif node.type in PROCEDURAL_TEXTURES or (node.type == "TEX_IMAGE" and node.projection == "BOX"):
                vector = node.inputs.get("Vector")
                if vector is not None and not vector.is_linked:
                    unconnected.append((vector, "UV" if node.type == "TEX_IMAGE" else "Generated"))
        if unconnected:
            coordinates = tree.nodes.new("ShaderNodeTexCoord")
            coordinates.label = "Original Texture Coordinates"
            node = unconnected[0][0].node
            x, y = node.location
            coordinates.location = (x - 430, y)
            for label in {label for _, label in unconnected}:
                connect_rest_projection(tree, coordinates.outputs[label],
                                        [socket for socket, source in unconnected if source == label],
                                        REST_GENERATED, "Generated")
