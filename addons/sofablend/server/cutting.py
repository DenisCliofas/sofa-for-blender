# SPDX-License-Identifier: GPL-3.0-or-later
import numpy as np

from topology import boundary_triangles, cell_bounds, sphere_hits, triangle_hits
from server.scene_build import DENSE_BODY_TETS, SofaScene


def require_finite(positions, name, role, ids=None):
    finite = np.isfinite(positions)
    if finite.all():
        return
    bad = np.flatnonzero(~finite.all(axis=1))
    first = int(ids[bad[0]] if ids is not None else bad[0])
    raise RuntimeError(f"SOFA returned non-finite {role} positions on {name!r} "
                       f"({len(bad)} invalid vertices, first index {first})")


def pair_attachments(spec):
    from scipy.spatial import cKDTree

    bodies = spec["bodies"]
    for attachment in spec["attachments"]:
        source, target = bodies[attachment["source"]], bodies[attachment["target"]]
        first, second = np.asarray(attachment["first"]), np.asarray(attachment["second"])
        a, b = np.asarray(source["vertices"])[first], np.asarray(target["vertices"])[second]
        _, matches = cKDTree(b).query(a)
        if len(np.unique(matches)) != len(matches):
            raise ValueError(f"Attachment '{attachment['name']}' needs distinct nearby vertex pairs")
        second = second[matches]
        keep = ~(np.isin(first, source["fixed"]) & np.isin(second, target["fixed"]))
        if keep.any():
            yield {**attachment, "first": first[keep], "second": second[keep], "rest": (b[matches] - a)[keep]}


class CuttingScene:
    """Keep Blender's shared buffer and interaction IDs stable across SOFA graph rebuilds."""

    def __init__(self, spec):
        self.spec = spec
        self.attachments = list(pair_attachments(spec)) if spec["attachments"] else []
        # Keep each body's FEM formulation stable across the rebuilds caused by cuts.
        self.bodies = [{**body, "dense_fem": len(body["tets"]) >= DENSE_BODY_TETS} for body in spec["bodies"]]
        self.rest = [np.asarray(body["vertices"], dtype=float) for body in self.bodies]
        self.tets = [np.asarray(body["tets"], dtype=int) for body in self.bodies]
        self.indices = [np.arange(len(body["vertices"])) for body in self.bodies]
        self.lookup = [indices.copy() for indices in self.indices]
        self.offsets = []
        self.original_counts = [len(points) for points in self.rest]
        self.loaded_cutter = False
        offset = 0
        for body in self.bodies:
            self.offsets.append(offset)
            offset += len(body["vertices"]) + len(body["render_vertices"])
        self.scene = self.build()

    def build(self):
        attachments = []
        for entry in self.attachments:
            first = self.lookup[entry["source"]][entry["first"]]
            second = self.lookup[entry["target"]][entry["second"]]
            keep = (first >= 0) & (second >= 0)
            if keep.any():
                attachments.append({**entry, "first": first[keep].tolist(), "second": second[keep].tolist(),
                                    "rest": entry["rest"][keep].tolist()})
        return SofaScene({**self.spec, "bodies": self.bodies, "attachments": attachments})

    def remove(self, triangles, spheres):
        if not triangles and not spheres:
            return []
        strokes = [(entry["body"], np.asarray(entry["triangles"], dtype=float)) for entry in triangles]
        volumes = [(np.asarray(entry["center"], dtype=float), entry["radius"]) for entry in spheres]
        changes = []
        remaps = {}
        for index, (body, tets) in enumerate(zip(self.bodies, self.tets, strict=True)):
            if not body["cuttable"] or not len(tets):
                continue
            cuts = [tri for target, strip in strokes if target is None or target == index for tri in strip]
            if not cuts and not volumes:
                continue
            state = self.scene.outputs[index][0]
            cells = state.position.array()[self.lookup[index][tets]]
            bounds = cell_bounds(cells)
            removed = np.zeros(len(tets), dtype=bool)
            for triangle in cuts:
                removed[triangle_hits(cells, bounds, triangle)] = True
            for center, radius in volumes:
                removed[sphere_hits(cells, bounds, center, radius)] = True
            if not removed.any():
                continue
            tets = tets[~removed]
            indices = np.unique(tets)
            keep = self.lookup[index][indices]
            remaps[index] = (state.position.array()[keep], state.velocity.array()[keep])
            changes.append(self.set_topology(index, tets, indices, self.rest[index], int(removed.sum())))

        if changes:
            self.rebuild(remaps)
        return changes

    def set_topology(self, index, tets, ids, rest, removed, *, refined=False):
        lookup = np.full(len(rest), -1, dtype=int)
        lookup[ids] = np.arange(len(ids))
        body = self.bodies[index]
        vertices = rest[ids]
        fixed = lookup[np.asarray(self.spec["bodies"][index]["fixed"], dtype=int)]
        boundary = boundary_triangles(tets)
        cells = vertices[lookup[tets]]
        volume = np.linalg.det(cells[:, 1:] - cells[:, :1]).sum() / 6
        self.bodies[index] = {
            **body, "vertices": vertices.tolist(), "tets": lookup[tets].tolist(),
            "fixed": fixed[fixed >= 0].tolist(), "boundary": lookup[boundary].tolist(),
            "mass": volume * body["density"], "render_vertices": [],
            "refined_mass": refined or body.get("refined_mass", False),
        }
        self.tets[index], self.indices[index], self.lookup[index], self.rest[index] = tets, ids, lookup, rest
        return {"body": index, "vertices": ids.tolist(), "rest": vertices.tolist(),
                "boundary": boundary.tolist(), "removed": removed,
                "refined": len(tets) if refined else 0}

    def refine(self, entry):
        from server.refined_cut import cut_plane, load_cutter, retained_indices, validate_subdivision

        index = entry["body"]
        body = self.bodies[index]
        if not body["cuttable"] or not body["tets"]:
            return None
        if body["collision"] and body["self_collision"]:
            raise ValueError("Refined cuts require Self Collision to be off for this body")
        if not self.loaded_cutter:
            load_cutter(entry["plugin"])
            self.loaded_cutter = True
        state = self.scene.outputs[index][0]
        start = state.position.array().copy()
        rest = self.rest[index][self.indices[index]]
        velocity = state.velocity.array().copy()
        tets = np.asarray(body["tets"], dtype=int)
        plane = entry["plane"]
        # SOFA interpolates the scratch state's free velocities alongside physical velocities.
        # Encode source IDs there so survivors can be identified after swap-and-remove.
        source = np.arange(1, len(start) + 1, dtype=float)
        tags = np.column_stack((source, source ** 2, source ** 3))
        points, refined, rest_points, velocities, new_tags = cut_plane(
            start, tets, plane, rest=rest, velocity=velocity, tags=tags,
        )
        if any(array.shape != points.shape or not np.isfinite(array).all()
               for array in (rest_points, velocities, new_tags)):
            raise ValueError("MeshRefinement returned invalid vertex state")
        used, compact = np.unique(refined, return_inverse=True)
        refined = validate_subdivision(compact.reshape(-1, 4), rest_points[used], points[used])
        points, rest_points, velocities = points[used], rest_points[used], velocities[used]
        old, new = retained_indices(new_tags[used], len(start))
        protected = set(self.spec["bodies"][index]["fixed"])
        for attachment in self.attachments:
            if attachment["source"] == index:
                protected.update(attachment["first"])
            if attachment["target"] == index:
                protected.update(attachment["second"])
        anchors = self.lookup[index][np.array(sorted(protected), dtype=int)]
        anchors = anchors[anchors >= 0]
        keep = np.isin(old, anchors)
        if (keep.sum() != len(anchors)
                or not np.allclose(points[new[keep]], start[old[keep]], rtol=0, atol=1e-9)):
            raise ValueError("The cut would move a fixed or attached vertex. Move the cut away from the anchors.")
        ids = np.full(len(used), -1, dtype=int)
        ids[new] = self.indices[index][old]
        added = ids < 0
        total = len(self.rest[index])
        ids[added] = np.arange(total, total + added.sum())
        stable_rest = np.vstack((self.rest[index], rest_points[added]))
        stable_rest[ids] = rest_points
        change = self.set_topology(index, ids[refined], ids, stable_rest, 0, refined=True)
        self.rebuild({index: (points, velocities)})
        return change

    def rebuild(self, replacements):
        previous = self.scene
        self.scene = self.build()
        try:
            self.copy_state(previous, replacements)
        finally:
            previous.close()

    def copy_state(self, previous, replacements):
        scene = self.scene
        scene.root.time.value = previous.root.time.value
        scene.plane_poses = previous.plane_poses.copy()
        for index, outputs in scene.outputs.items():
            old, new = previous.outputs[index][0], outputs[0]
            positions, velocities = replacements.get(index, (old.position.array(), old.velocity.array()))
            new.position.value = positions
            new.velocity.value = velocities
        for old, new in zip((*previous.spheres, *previous.rigids, previous.probe_state),
                            (*scene.spheres, *scene.rigids, scene.probe_state), strict=True):
            new.position.value = old.position.array()
        for old, new in zip(previous.sphere_models, scene.sphere_models, strict=True):
            new.active.value = old.active.value
        for (old, old_models), (new, new_models) in zip(previous.box_jaws, scene.box_jaws, strict=True):
            new.position.value = old.position.array()
            for old_model, new_model in zip(old_models, new_models, strict=True):
                new_model.active.value = old_model.active.value
        scene.probe.active.value = previous.probe.active.value

    def step(self, centers, poses, count, interaction):
        changes = self.remove(interaction.get("cuts", []), interaction.get("melts", []))
        notices = []
        for entry in interaction.get("refined_cuts", []):
            try:
                change = self.refine(entry)
            except ValueError as error:
                notices.append(str(error))
                continue
            if change is not None:
                changes.append(change)
        iterations = self.scene.step(centers, poses, count, {
            **interaction, "holds": self.remap_grips(interaction["holds"]),
            "needle_holds": self.remap_grips(interaction["needle_holds"]),
        })
        return iterations, changes, notices

    def remap_grips(self, entries):
        holds = []
        for entry in entries:
            indices = self.lookup[entry["body"]][entry["indices"]]
            keep = indices >= 0
            if keep.any():
                holds.append({**entry, "indices": indices[keep].tolist(),
                              "targets": np.asarray(entry["targets"])[keep].tolist()})
                if "stiffness" in entry:
                    holds[-1]["stiffness"] = np.asarray(entry["stiffness"])[keep].tolist()
        return holds

    def write_positions(self, buffer):
        added = []
        for index, outputs in self.scene.outputs.items():
            offset = self.offsets[index]
            count = self.original_counts[index]
            ids = self.indices[index]
            positions = outputs[0].position.array()
            body = self.bodies[index]
            require_finite(positions, body.get("mesh_name", f"Body {index + 1}"), "vertex", ids)
            original = ids < count
            buffer[offset + ids[original]] = positions[original]
            if not original.all():
                added.append({"body": index, "indices": ids[~original].tolist(), "positions": positions[~original].tolist()})
            if len(outputs) == 2:
                render = outputs[1].position.array()
                require_finite(render, body.get("render_name", f"Body {index + 1}"), "render")
                buffer[offset + count:offset + count + len(render)] = render
        return added

    def close(self):
        self.scene.close()
