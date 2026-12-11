# SPDX-License-Identifier: GPL-3.0-or-later
import os

import numpy as np
import Sofa.Core
import Sofa.Simulation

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
    "LinearSolver.Direct",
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


class SofaScene:
    def __init__(self, spec):
        self.dt = spec["dt"]
        self.solver_threads = min(4, os.cpu_count() or 1)
        self.root = Sofa.Core.Node("root")
        self.root.addObject("RequiredPlugin", pluginName=[f"Sofa.Component.{name}" for name in PLUGINS])
        self.planes = spec["planes"]
        self.plane_poses = np.asarray([plane["pose"] for plane in self.planes], dtype=float)
        self.plane_fields = [[] for _ in self.planes]
        if self.planes:
            self.root.addObject("RequiredPlugin", name="planePlugin", pluginName=["Sofa.Component.MechanicalLoad"])
        self.root.dt.value = self.dt
        self.root.gravity.value = spec["gravity"]
        self.root.addObject("FreeMotionAnimationLoop", computeBoundingBox=False)
        self.solver = self.root.addObject(
            "BlockGaussSeidelConstraintSolver",
            maxIterations=spec["contact_iterations"],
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
        self.root.addObject(
            "CollisionResponse", response="FrictionContactConstraint", responseParams=f'mu={spec["friction"]}',
        )
        self.grip_fields = {}
        self.active_grips = set()
        self.needle_fields = {}
        self.active_needles = set()
        self.outputs = {index: self.add_body(index, body) for index, body in enumerate(spec["bodies"])
                        if body["vertices"]}
        self.sphere_models = []
        self.spheres = [self.add_sphere(i, sphere) for i, sphere in enumerate(spec["spheres"])]
        self.rigids = [self.add_rigid(i, rigid) for i, rigid in enumerate(spec["rigids"])]
        self.box_jaws = [self.add_box_jaw(i, jaw) for i, jaw in enumerate(spec["box_jaws"])]
        probe = self.root.addChild("tissueProbe")
        self.probe_state = probe.addObject("MechanicalObject", template="Vec3", position=[[0, 0, 0]])
        self.probe = probe.addObject(
            "SphereCollisionModel", radius=0.001, active=False, simulated=False, moving=True,
        )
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
        # Dense contact can spend much of the step projecting the compliance matrix.
        # Keep the sequential path for small meshes, where task overhead can dominate.
        node.addObject("SparseLDLSolver", template="CompressedRowSparseMatrixMat3x3",
                       parallelInverseProduct=self.solver_threads > 1 and len(body["tets"]) >= 10_000,
                       nbThreads=self.solver_threads)
        node.addObject("TetrahedronSetTopologyContainer", name="topology", tetrahedra=body["tets"])
        state = node.addObject("MechanicalObject", name="dofs", template="Vec3", position=body["vertices"])
        if body.get("refined_mass"):
            node.addObject("DiagonalMass", massDensity=body["density"])
        else:
            node.addObject("UniformMass", totalMass=body["mass"])
        node.addObject(
            "TetrahedronFEMForceField",
            youngModulus=body["young_modulus"],
            poissonRatio=body["poisson_ratio"],
            method="large",
        )
        if body["fixed"]:
            node.addObject("FixedProjectiveConstraint", indices=body["fixed"])
        if body["graspable"]:
            self.grip_fields[index] = self.add_spring_field(node, f"gripTargets{index}", body["vertices"])
        if body["puncturable"]:
            self.needle_fields[index] = self.add_spring_field(node, f"needleTargets{index}", body["vertices"])
        node.addObject("LinearSolverConstraintCorrection")
        if body["collision"]:
            collision, _, _ = self.add_collision_mesh(
                node, body["vertices"], body["boundary"], body["contact_offset"],
                simulated=True, self_collision=body["self_collision"],
            )
            collision.addObject("IdentityMapping")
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

    @staticmethod
    def add_collision_mesh(node, vertices, triangles, offset, *, simulated, self_collision=False):
        collision = node.addChild("collision")
        collision.addObject("MeshTopology", triangles=triangles)
        state = collision.addObject("MechanicalObject", template="Vec3", position=vertices)
        models = [
            collision.addObject(
                model, simulated=simulated, moving=True, selfCollision=self_collision, contactDistance=offset,
            ) for model in ("TriangleCollisionModel", "LineCollisionModel", "PointCollisionModel")
        ]
        return collision, state, models

    def add_sphere(self, index, sphere):
        node = self.root.addChild(f"sphere{index}")
        state = node.addObject("MechanicalObject", template="Vec3", position=[sphere["center"]])
        self.sphere_models.append(node.addObject(
            "SphereCollisionModel", radius=sphere["radius"], contactDistance=sphere["contact_offset"],
            simulated=False, moving=True,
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

    def step(self, centers, poses, count, interaction):
        self.active_grips = self.update_grips(self.grip_fields, self.active_grips,
                                              interaction["holds"], interaction["stiffness"])
        self.active_needles = self.update_grips(self.needle_fields, self.active_needles,
                                                interaction["needle_holds"], 0)
        probe = interaction["probe"]
        was_active = self.probe.active.value
        self.probe.active.value = probe is not None
        if probe is not None:
            start_probe = (self.probe_state.position.array()[0].copy() if was_active else np.asarray(probe["start"]))
            delta_probe = np.asarray(probe["center"]) - start_probe
            self.probe.listRadius.value = [probe["radius"]]
        targets = [np.asarray(center, dtype=float).reshape(1, 3) for center in centers]
        closed_jaws = set(interaction["closed_jaws"])
        starts = []
        for index, (model, state, target) in enumerate(zip(self.sphere_models, self.spheres, targets, strict=True)):
            enabled = index not in closed_jaws
            # A closed jaw grips through springs. On release, resume contact at the open pose.
            starts.append(target if enabled and not model.active.value else state.position.array().copy())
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
        peak_iterations = 0
        for step in range(1, count + 1):
            alpha = step / count
            if probe is not None:
                self.probe_state.position.value = [list(start_probe + delta_probe * alpha)]
            for state, start, target in zip(self.spheres, starts, targets, strict=True):
                position = start + (target - start) * alpha
                state.position.value = position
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
            Sofa.Simulation.animate(self.root, self.dt)
            peak_iterations = max(peak_iterations, self.solver.currentIterations.value)
        self.plane_poses = plane_targets
        return peak_iterations

    def close(self):
        Sofa.Simulation.unload(self.root)
