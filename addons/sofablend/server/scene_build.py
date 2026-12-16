# SPDX-License-Identifier: GPL-3.0-or-later
from functools import cache
from math import ceil
import os
from pathlib import Path

import numpy as np
import Sofa.Core
import Sofa.Simulation
import SofaRuntime

PLUGINS = (
    "AnimationLoop",
    "Collision.Detection.Algorithm",
    "Collision.Detection.Intersection",
    "Collision.Geometry",
    "Collision.Response.Contact",
    "Constraint.Lagrangian.Correction",
    "Constraint.Lagrangian.Model",
    "Constraint.Lagrangian.Solver",
    "Constraint.Projective",
    "Mapping.Linear",
    "Mapping.NonLinear",
    "Mass",
    "ODESolver.Backward",
    "SolidMechanics.FEM.Elastic",
    "SolidMechanics.Spring",
    "StateContainer",
    "Topology.Container.Constant",
    "Topology.Container.Dynamic",
)

DENSE_BODY_TETS = 10_000
FAST_FEM = "FastTetrahedralCorotationalForceField"
METIS_PLUGIN = "Sofa.Metis"
MAX_SWEEP_STEPS = 12


def required_plugins(iterative):
    solver = "LinearSolver.Iterative" if iterative else "LinearSolver.Direct"
    return [f"Sofa.Component.{name}" for name in (*PLUGINS, solver)]


@cache
def enable_metis():
    library = "Sofa.Metis.dll" if os.name == "nt" else "libSofa.Metis.so"
    paths = SofaRuntime.PluginRepository.getPaths()
    return any((Path(path) / library).is_file() for path in paths) and SofaRuntime.importPlugin(METIS_PLUGIN)


class SofaScene:
    def __init__(self, spec):
        self.dt = spec["dt"]
        self.alarm_distance = spec["alarm_distance"]
        solver_mode = spec.get("solver_mode", "DIRECT")
        self.iterative = solver_mode != "DIRECT"
        self.penalty_contact = solver_mode == "PENALTY"
        self.contact_properties = {"contactStiffness": spec["contact_stiffness"]} if self.penalty_contact else {}
        self.solver_threads = min(4, os.cpu_count() or 1)
        self.root = Sofa.Core.Node("root")
        self.root.addObject("RequiredPlugin", pluginName=required_plugins(self.iterative))
        dense_bodies = any(body.get("dense_fem") for body in spec["bodies"])
        factory_entry = getattr(getattr(Sofa.Core, "ObjectFactory", None), "getComponent", None)
        self.has_fast_fem = ((self.iterative or dense_bodies) and factory_entry is not None
                             and "Vec3d" in getattr(factory_entry(FAST_FEM), "templates", ()))
        self.has_metis = not self.iterative and dense_bodies and enable_metis()
        if self.has_metis:
            self.root.addObject("RequiredPlugin", name="metisPlugin", pluginName=[METIS_PLUGIN])
        self.planes = spec["planes"]
        self.plane_poses = np.asarray([plane["pose"] for plane in self.planes], dtype=float)
        self.plane_fields = [[] for _ in self.planes]
        if self.planes:
            self.root.addObject("RequiredPlugin", name="planePlugin", pluginName=["Sofa.Component.MechanicalLoad"])
        self.root.dt.value = self.dt
        self.root.gravity.value = spec["gravity"]
        self.solver = None
        if self.penalty_contact:
            self.root.addObject("DefaultAnimationLoop", computeBoundingBox=False)
        else:
            self.contact_limit = spec["contact_iterations"]
            self.root.addObject("FreeMotionAnimationLoop", computeBoundingBox=False)
            self.solver = self.root.addObject(
                "BlockGaussSeidelConstraintSolver",
                maxIterations=self.contact_limit,
                tolerance=spec["contact_tolerance"],
            )
        self.root.addObject("CollisionPipeline")
        self.root.addObject("BruteForceBroadPhase")
        self.root.addObject("BVHNarrowPhase")
        self.root.addObject(
            "MinProximityIntersection",
            alarmDistance=spec["alarm_distance"],
            contactDistance=spec["contact_distance"],
        )
        if self.penalty_contact:
            self.root.addObject("CollisionResponse", response="PenalityContactForceField")
        else:
            self.root.addObject(
                "CollisionResponse", response="FrictionContactConstraint", responseParams=f'mu={spec["friction"]}',
            )
        self.grip_fields = {}
        self.active_grips = set()
        self.needle_fields = {}
        self.active_needles = set()
        self.outputs = {index: self.add_body(index, body) for index, body in enumerate(spec["bodies"])
                        if body["vertices"]}
        self.collision_bodies = [
            (outputs[0], spec["bodies"][index]["contact_offset"])
            for index, outputs in self.outputs.items() if spec["bodies"][index]["collision"]
        ]
        self.sphere_sizes = [(sphere["radius"], sphere["contact_offset"]) for sphere in spec["spheres"]]
        self.sphere_models = []
        self.spheres = [self.add_sphere(i, sphere) for i, sphere in enumerate(spec["spheres"])]
        self.rigids = [self.add_rigid(i, rigid) for i, rigid in enumerate(spec["rigids"])]
        self.box_jaws = [self.add_box_jaw(i, jaw) for i, jaw in enumerate(spec["box_jaws"])]
        probe = self.root.addChild("tissueProbe")
        self.probe_state = probe.addObject("MechanicalObject", template="Vec3", position=[[0, 0, 0]])
        self.probe = probe.addObject(
            "SphereCollisionModel", radius=0.001, active=False, simulated=False, moving=True,
            **self.contact_properties,
        )
        self.probe_radius = None
        for index, attachment in enumerate(spec["attachments"]):
            self.add_attachment(index, attachment)
        Sofa.Simulation.initRoot(self.root)

    def add_attachment(self, index, attachment):
        self.root.addObject(
            "BilateralLagrangianConstraint", name=f"attachment{index}", template="Vec3",
            object1=f'@body{attachment["source"]}/dofs', object2=f'@body{attachment["target"]}/dofs',
            first_point=attachment["first"], second_point=attachment["second"],
            rest_vector=attachment["rest"],
        )

    def add_body(self, index, body):
        node = self.root.addChild(f"body{index}")
        node.addObject(
            "EulerImplicitSolver", rayleighMass=body["rayleigh_mass"],
            rayleighStiffness=body["rayleigh_stiffness"],
        )
        if self.iterative:
            node.addObject("CGLinearSolver", template="GraphScattered", iterations=25, tolerance=1e-9, threshold=1e-9)
        else:
            # Dense contact benefits from parallel compliance projection. Small meshes can be cheaper serially.
            ordering = {}
            if self.has_metis and body.get("dense_fem"):
                node.addObject("MetisOrderingMethod", name="ordering")
                ordering["orderingMethod"] = "@ordering"
            node.addObject("SparseLDLSolver", template="CompressedRowSparseMatrixMat3x3",
                           parallelInverseProduct=self.solver_threads > 1 and len(body["tets"]) >= DENSE_BODY_TETS,
                           nbThreads=self.solver_threads, **ordering)
        node.addObject("TetrahedronSetTopologyContainer", name="topology", tetrahedra=body["tets"])
        state = node.addObject("MechanicalObject", name="dofs", template="Vec3", position=body["vertices"])
        if body.get("refined_mass"):
            node.addObject("DiagonalMass", massDensity=body["density"])
        else:
            node.addObject("UniformMass", totalMass=body["mass"])
        material = {"youngModulus": body["young_modulus"], "poissonRatio": body["poisson_ratio"]}
        if self.has_fast_fem and (self.iterative or body.get("dense_fem")):
            node.addObject("TetrahedronSetGeometryAlgorithms", template="Vec3d")
            node.addObject(FAST_FEM, template="Vec3d", **material)
        else:
            node.addObject("TetrahedronFEMForceField", method="large", **material)
        if body["fixed"]:
            node.addObject("FixedProjectiveConstraint", indices=body["fixed"])
        if body["graspable"]:
            self.grip_fields[index] = self.add_spring_field(node, f"gripTargets{index}", body["vertices"])
        if body["puncturable"]:
            self.needle_fields[index] = self.add_spring_field(node, f"needleTargets{index}", body["vertices"])
        if self.iterative and not self.penalty_contact:
            # Approximate contact compliance with inverse nodal mass, without factoring the FEM system.
            node.addObject(
                "UncoupledConstraintCorrection", defaultCompliance=len(body["vertices"]) / body["mass"],
                useOdeSolverIntegrationFactors=True,
            )
        elif not self.iterative:
            node.addObject("LinearSolverConstraintCorrection")
        if body["collision"]:
            # PointCollisionModel includes every mapped point. Keep interior FEM vertices out of contact.
            boundary = np.asarray(body["boundary"], dtype=int)
            surface_ids, surface = np.unique(boundary, return_inverse=True)
            vertices = np.asarray(body["vertices"])[surface_ids]
            collision, surface_state, _ = self.add_collision_mesh(
                node, vertices, surface.reshape(boundary.shape), body["contact_offset"],
                simulated=True, self_collision=body["self_collision"],
            )
            collision.addObject("SubsetMapping", input="@../dofs", output=surface_state.getLinkPath(),
                                indices=surface_ids.tolist())
            for index, (plane, fields) in enumerate(zip(self.planes, self.plane_fields, strict=True)):
                point, normal = plane["pose"]
                fields.append(node.addObject(
                    "PlaneForceField", name=f"quickPlane{index}", normal=normal,
                    d=float(np.dot(point, normal)), stiffness=plane["stiffness"],
                ))
        outputs = [state]
        if body["render_vertices"]:
            visual = node.addChild("render")
            outputs.append(visual.addObject(
                "MechanicalObject", name="dofs", template="Vec3", position=body["render_vertices"],
            ))
            visual.addObject(
                "BarycentricMapping", input="@../dofs", output="@dofs", input_topology="@../topology",
                mapForces=False, mapConstraints=False, mapMasses=False,
            )
        return outputs

    def add_spring_field(self, node, name, vertices):
        targets = self.root.addChild(name).addObject(
            "MechanicalObject", name="dofs", template="Vec3", position=vertices,
        )
        springs = node.addObject(
            "RestShapeSpringsForceField", name=name, external_rest_shape=f"@../{name}/dofs",
            points=[0], external_points=[0], stiffness=[0], recompute_indices=True,
        )
        return targets, springs

    def add_collision_mesh(self, node, vertices, triangles, offset, *, simulated, self_collision=False):
        collision = node.addChild("collision")
        collision.addObject("MeshTopology", triangles=triangles)
        state = collision.addObject("MechanicalObject", template="Vec3", position=vertices)
        models = [
            collision.addObject(
                model, simulated=simulated, moving=True, selfCollision=self_collision, contactDistance=offset,
                **self.contact_properties,
            ) for model in ("TriangleCollisionModel", "LineCollisionModel", "PointCollisionModel")
        ]
        return collision, state, models

    def add_sphere(self, index, sphere):
        node = self.root.addChild(f"sphere{index}")
        state = node.addObject("MechanicalObject", template="Vec3", position=[sphere["center"]])
        self.sphere_models.append(node.addObject(
            "SphereCollisionModel", radius=sphere["radius"], contactDistance=sphere["contact_offset"],
            simulated=False, moving=True, **self.contact_properties,
        ))
        return state

    def add_rigid(self, index, rigid):
        node = self.root.addChild(f"rigid{index}")
        state = node.addObject("MechanicalObject", template="Rigid3", position=[rigid["pose"]])
        collision, _, _ = self.add_collision_mesh(
            node, rigid["vertices"], rigid["triangles"], rigid["contact_offset"], simulated=False,
        )
        collision.addObject("RigidMapping", globalToLocalCoords=True)
        return state

    def add_box_jaw(self, index, jaw):
        node = self.root.addChild(f"boxJaw{index}")
        _, state, models = self.add_collision_mesh(node, jaw["vertices"], jaw["triangles"], 0, simulated=False)
        for model in models:
            model.active.value = not jaw["closed"]
        return state, models

    @staticmethod
    def update_grips(fields, previous, holds, stiffness):
        active = {entry["body"] for entry in holds}
        for index in previous - active:
            _, field = fields[index]
            field.stiffness.value = [0]
            field.points.value = [0]
            field.external_points.value = [0]
        for entry in holds:
            targets, field = fields[entry["body"]]
            indices = entry["indices"]
            with targets.position.writeable() as points:
                points[indices] = entry["targets"]
            field.points.value = indices
            field.external_points.value = indices
            field.stiffness.value = entry.get("stiffness", [stiffness])
        return active

    def sphere_sweep_steps(self, sweeps, count):
        bounds = None
        for start, delta, radius, offset in sweeps:
            # Aim for four samples per radius of travel near a soft body.
            steps = min(MAX_SWEEP_STEPS, ceil(4 * np.linalg.norm(delta) / radius))
            if steps <= count:
                continue
            if bounds is None:
                bounds = [(points.min(axis=0), points.max(axis=0), padding)
                          for state, padding in self.collision_bodies if len(points := state.position.array())]
            end = start + delta
            lower, upper = np.minimum(start, end), np.maximum(start, end)
            reach = radius + offset + self.alarm_distance
            if any(np.all(upper + reach + padding >= body_min) and np.all(lower - reach - padding <= body_max)
                   for body_min, body_max, padding in bounds):
                count = steps
        return count

    def step(self, centers, poses, count, interaction):
        self.active_grips = self.update_grips(self.grip_fields, self.active_grips,
                                              interaction["holds"], interaction["stiffness"])
        self.active_needles = self.update_grips(self.needle_fields, self.active_needles,
                                                interaction["needle_holds"], 0)
        probe = interaction["probe"]
        was_active = self.probe.active.value
        self.probe.active.value = probe is not None
        sweeps = []
        if probe is not None:
            start_probe = (self.probe_state.position.array()[0].copy() if was_active else np.asarray(probe["start"]))
            delta_probe = np.asarray(probe["center"]) - start_probe
            if self.probe_radius != probe["radius"]:
                self.probe_radius = probe["radius"]
                self.probe.listRadius.value = [self.probe_radius]
            sweeps.append((start_probe, delta_probe, probe["radius"], 0.0))
        targets = [np.asarray(center, dtype=float) for center in centers]
        closed_jaws = set(interaction["closed_jaws"])
        sphere_motion = []
        for index, (model, state, target) in enumerate(zip(self.sphere_models, self.spheres, targets, strict=True)):
            enabled = index not in closed_jaws
            # A closed jaw grips through springs. On release, resume contact at the open pose.
            start = target if enabled and not model.active.value else state.position.array()[0].copy()
            delta = target - start
            sphere_motion.append((state, start, delta))
            if enabled:
                sweeps.append((start, delta, *self.sphere_sizes[index]))
            model.active.value = enabled
        rigid_motion = []
        for state, pose in zip(self.rigids, poses, strict=True):
            start = state.position.array().reshape(7).copy()
            target = np.asarray(pose, dtype=float)
            if np.dot(start[3:], target[3:]) < 0:
                target[3:] *= -1
            rigid_motion.append((state, start, target - start))
        jaw_motion = []
        for (state, models), jaw in zip(self.box_jaws, interaction["box_jaws"], strict=True):
            target = np.asarray(jaw["vertices"], dtype=float)
            enabled = not jaw["closed"]
            start = target if enabled and not models[0].active.value else state.position.array().copy()
            for model in models:
                model.active.value = enabled
            jaw_motion.append((state, start, target - start))
        plane_targets = np.asarray(interaction["planes"], dtype=float)
        plane_change = plane_targets - self.plane_poses
        steps = self.sphere_sweep_steps(sweeps, count)
        # Keep the same simulated time per update for timeline sync and recorded tool motion.
        dt = self.dt * count / steps
        self.root.dt.value = dt
        peak_iterations = 0
        for step in range(1, steps + 1):
            alpha = step / steps
            if probe is not None:
                self.probe_state.position.value = [list(start_probe + delta_probe * alpha)]
            for state, start, delta in sphere_motion:
                state.position.value = (start + delta * alpha).reshape(1, 3)
            for state, start, delta in rigid_motion:
                pose = start + delta * alpha
                pose[3:] /= np.linalg.norm(pose[3:])
                state.position.value = pose.reshape(1, 7)
            for state, start, delta in jaw_motion:
                state.position.value = start + delta * alpha
            for plane, target, fields in zip(self.plane_poses + plane_change * alpha, plane_targets,
                                              self.plane_fields, strict=True):
                point, normal = plane
                length = np.linalg.norm(normal)
                normal = normal / length if length > 1e-9 else target[1]
                distance = float(np.dot(point, normal))
                for field in fields:
                    field.normal.value = normal
                    field.d.value = distance
            Sofa.Simulation.animate(self.root, dt)
            if self.solver is not None:
                # SOFA can report one past the limit when the contact solve exhausts its budget.
                iterations = min(self.solver.currentIterations.value, self.contact_limit)
                peak_iterations = max(peak_iterations, iterations)
        self.plane_poses = plane_targets
        return peak_iterations

    def close(self):
        Sofa.Simulation.unload(self.root)
