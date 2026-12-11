SOFA for Blender: design document and build instructions for an AI agent
INTERNAL

This document tells an AI coding agent how to build a Blender add-on that simulates soft tissue, rigid instruments, cutting, grasping, needle puncturing and suturing with the open-source SOFA framework through its Python bindings (SofaPython3). Blender shows and edits everything; SOFA only computes.

It describes behaviour and architecture. It deliberately contains no code from any proprietary engine or exporter: build everything from Blender's public Python API and SOFA's public components.

1. Goals and non-goals
Goals

An artist or engineer turns Blender collections into simulated bodies, presses Play in the 3D view and sees soft tissue deform, collide, get grasped, cut, punctured and sutured, in real time or close to it.
The user decides by hand what each collection is: Soft body (volumetric, tetrahedra), Sheet (thin surface, triangles, optional), Rigid body (a collider that does not deform) or Ignored. Nothing is inferred from an external exporter or naming convention beyond the simple, documented vertex-group names in section 6.
Quick tools to try a scene without building instruments: sphere, capsule and plane colliders, cutting blade, melting sphere, grasper, a mouse-driven Tissue Tool (grab, poke, cut), a needle with click-to-stitch, and a suture thread.
Every feature has a headless test (blender --background --python tests/test_x.py).
Non-goals (first versions)

Haptics, tracking hardware, VR.
Exporting to a runtime product. The add-on is an authoring and prototyping tool.
Fluids (SOFA's SPH plugin can come later, behind a feature flag).
2. Golden-rules check (VirtaMed engineering rules for new projects)
#	Rule	Status	Note
1	No custom hardware	✅	Runs on an ordinary laptop or PC.
2	Web-based only	❌	A Blender add-on is a desktop authoring tool. Exception that needs CTO approval, or a decision that internal content-authoring tools are out of scope of rule 2. A compliant alternative for the viewer side: export the simulated scene to glTF and review it in a three.js page.
3	No Unity	✅	Blender and SOFA only.
4	Fuse only where needed	✅	No Fuse; SOFA (LGPL) instead.
5	No NDI/Ascension	✅	Mouse and keyboard only.
6	Code on GitHub (virtamed org)	✅	New repository in the virtamed organisation.
7	GitHub Actions	✅	Headless Blender tests in CI (section 12).
8	Shareable Azure link from day one	⚠️	Not applicable to a desktop add-on as such. Publish the test report and a short demo video or glTF viewer page as a Static Web App so the link exists.
9	One case end to end first	✅	Milestone 1 (section 13).
10	AI-assisted development	✅	This document is written for an AI agent.
Exceptions requiring Christian Kriebel's approval: rule 2 (desktop add-on).

3. Licences
Blender add-ons that import bpy are GPL-compatible by necessity: license the add-on GPL-3.0-or-later.
SOFA is LGPL-2.1; SofaPython3 is LGPL as well. Using them from a GPL add-on is fine.
Tetrahedralisation: do not depend on TetGen (AGPL/commercial). Prefer fTetWild/pytetwild (MPL-2.0) or require the user to provide a tet mesh. CGAL-based SOFA plugins are GPL: allowed, but document it.
Beam/thread models: SOFA's BeamAdapter plugin is LGPL.
4. Architecture
Blender (UI, scene, meshes)                     SOFA (physics)
┌───────────────────────────────┐   build    ┌───────────────────────────────┐
│ sofablend/                    │ ─────────▶ │ root node                     │
│  props.py   settings on       │            │  animation loop, solvers,     │
│             Collection/Object │  per frame │  collision pipeline           │
│  scene_build.py  → SOFA graph │ ◀────────▶ │  one child node per body      │
│  session.py  Play/step/Stop   │  positions │  kinematic nodes per tool     │
│  tools/      quick tools      │            │                               │
│  ui.py       sidebar tabs     │            │                               │
└───────────────────────────────┘            └───────────────────────────────┘
4.1 Process model
SOFA must run with the same Python ABI as Blender's bundled Python, which rarely matches a prebuilt SofaPython3. Support both, behind one interface (Backend):

In-process backend (fast path): import Sofa, SofaRuntime in Blender's Python when a matching build is configured in the add-on preferences (path to SOFA, path to SofaPython3 site-packages). Check versions at load and refuse with a clear message otherwise.
Out-of-process backend (default, robust): a small Python server process running SOFA's own Python. Blender talks to it over a local socket (msgpack or JSON for commands) and shared memory (multiprocessing.shared_memory) for vertex arrays. The protocol is: build(scene_spec), step(kinematic_transforms, tool_commands) -> positions, events, stop(). A crash in SOFA then never takes Blender down.
The rest of the add-on only knows Backend.build/step/stop/set and plain numpy arrays.

4.2 Frame loop
Each Blender-side frame (a modal timer while playing):

Read the transforms of every kinematic object (rigid bodies, quick tools, needles) and every tool command (grab, cut, stitch).
Send them to SOFA, advance one or more SOFA steps (fixed dt, user setting).
Read back positions of each soft body's simulated mesh and of its mapped render mesh, plus events (cuts changed topology, needle punctures, contacts for debug).
Write positions into the Blender meshes with mesh.vertices.foreach_set('co', ...); replace topology only when SOFA reports a change.
4.3 Units and axes
Blender: Z up, scene unit scale (often millimetres). SOFA: unit-agnostic.
Choose SI (metres, kilograms, seconds) inside SOFA and convert at the boundary with the scene's unit_settings.scale_length. Gravity default (0, 0, -9.81) in Blender axes, so no axis swap is needed.
Keep conversion in one module (frames.py) with round-trip tests.
5. Bodies
5.1 Choosing the type (manual)
In the Bodies list (a UIList on the scene) the user adds collections and sets each one's Type: Soft body, Sheet, Rigid body, Ignored. A body is ready when its required meshes exist; the list shows a status icon and the reason when it is not.

5.2 Soft body
Required inside the collection:

Simulation mesh: a tet mesh. Either an object with a stored tet index array (custom property tets, int32 N×4) and its vertices, or a surface mesh the add-on tetrahedralises on demand (button Tetrahedralise, fTetWild, resolution setting) and caches as such an object.
Render mesh (optional): any mesh; SOFA maps it to the tets with a BarycentricMapping, so it follows the simulation. Without one, the tet surface is shown.
SOFA graph per soft body:

Body
├─ EulerImplicitSolver (rayleighStiffness, rayleighMass)
├─ SparseLDLSolver or CGLinearSolver
├─ MeshTopology / TetrahedronSetTopologyContainer (+ Modifier, + TopologicalChangeManager when cuttable)
├─ MechanicalObject (Vec3d)
├─ UniformMass (totalMass from density × volume) or MeshMatrixMass
├─ TetrahedronFEMForceField (youngModulus, poissonRatio, method="large")
├─ fixations (5.5)
├─ Collision child: surface topology + TriangleCollisionModel, LineCollisionModel, PointCollisionModel
│    mapped with IdentityMapping/BarycentricMapping
└─ Visual child: OglModel or a plain MechanicalObject mapped with BarycentricMapping (render mesh)
Settings (per body, live-tunable where SOFA allows): Young's modulus, Poisson ratio, density, Rayleigh damping, collision on/off, contact stiffness or friction, self collision, cuttable, graspable, puncturable.

5.3 Sheet (optional milestone)
Triangle surface with TriangularFEMForceField + TriangularBendingSprings; same tools.

5.4 Rigid body
A collection of meshes that SOFA treats as kinematic colliders following their Blender objects (a MechanicalObject with template="Rigid3d", collision models mapped with RigidMapping). They push soft bodies and never react. Each frame the add-on sets their pose from matrix_world.

5.5 Fixations
Vertex groups on the simulation mesh, by documented name prefixes:

Vertex group	Meaning	SOFA
FIX_<name>	held in place	FixedProjectiveConstraint (or FixedConstraint)
FIX_<name> + target object	held to a moving object (bone, instrument)	RestShapeSpringsForceField to a kinematic point set following the object, stiffness setting
ATTACH_<name> + other body	two soft bodies glued where they overlap	AttachProjectiveConstraint or BilateralLagrangianConstraint between the closest points
Each fixation is a row in the body's Fixations section with its stiffness and an optional Detach above force threshold.

6. Scene-wide simulation settings
Animation loop: FreeMotionAnimationLoop with GenericConstraintSolver (needed for contacts, grasping and needle constraints), or DefaultAnimationLoop for a simple first milestone.
Collision pipeline: CollisionPipeline, BruteForceBroadPhase + BVHNarrowPhase, LocalMinDistance (alarm and contact distances as settings), CollisionResponse (FrictionContactConstraint, friction setting).
Time step, steps per frame, gravity, real-time cap (do not run faster than real time unless asked).
7. Play, Pause, Stop
Play builds the SOFA scene from the ready bodies and tools, then steps every frame.
Pause keeps the state, Stop discards SOFA and puts every mesh and object back exactly as before Play (store rest vertex arrays and matrix_basis of everything that can move).
Play, Pause and Stop sit in every tab's header bar so they are reachable from anywhere.
Changing a live-tunable setting while playing sends it to SOFA on the next frame; anything else is read at Play and its field is disabled while playing.
8. Quick tools (Tools tab)
All tools are ordinary Blender objects with a settings PropertyGroup, created at the 3D cursor in a "Quick Tools" collection that is never a body.

Tool	Behaviour	SOFA
Sphere / Capsule	a kinematic rigid collider of the shape drawn	Rigid3d MechanicalObject + Sphere/Capsule or mesh collision models
Plane	infinite floor or wall on the object's local +Z side	PlaneForceField or a large triangle collision model
Blade	sweeping it through a cuttable body cuts it	each frame remove tets intersected by the blade's swept quad (TetrahedronSetTopologyModifier.removeTetrahedra), render mesh remapped
Melting sphere	removes tets inside its radius while active	same topology removal
Grasper	two jaws; closing them on tissue holds the vertices between them	jaw colliders + on close: constraints (BilateralLagrangianConstraint or stiff springs) from the touched vertices to the jaw; release on open
Needle	see section 9
Tissue Tool (a modal operator, Ctrl+T), modes cycled with Ctrl+Wheel, radius with Shift+Wheel, a circle preview and a label at the cursor; clicks off tissue go to Blender (orbit, zoom):

Grab: press on tissue grabs the vertices within the radius with a spring to the cursor (RestShapeSpringsForceField to a moving point), drag pulls in the view plane, release lets go; middle click pins, Backspace releases all.
Collide: a kinematic sphere comes in along the view and presses where clicked.
Cut: drag a line on a cuttable body, release cuts along it to the radius depth (blade sweep).
9. Needle, puncturing and stitching
9.1 Needle object
Shape: Straight (tip at the origin, shaft up local Z) or Curved (an arc of Curve Radius and Arc degrees around the origin in local XY, tip on local X; turning about local Z moves the tip along the arc). The mesh narrows to a sharp point over its last few radii, has a flat back end and is shaded smooth with a sharp back rim. Build rings with parallel transport so a curved tube never twists. Make it watertight.
The needle is kinematic, following its object.
Targets: a list of soft bodies it can puncture, each with its own settings (section 9.3). Picking a target turns on that body's Puncturable (and Cuttable if your puncture model needs topology changes).
9.2 Puncture model (to build on SOFA)
SOFA has no single "needle" component, so implement this logic in Python (a Sofa.Core.Controller inside the SOFA scene, or on the Blender side with the out-of-process backend):

Each step, intersect the needle's tip segment(s) with the target's surface triangles.
When the tip crosses a triangle while moving forward (tip displacement within ~60° of the tip direction) and the needle is within Puncturing Tolerance of the surface normal, create a puncture point: the crossing location, embedded in its tetrahedron (barycentric coords).
Constrain each puncture point to stay on the needle's centreline while letting the needle slide through it: a sliding constraint (SlidingLagrangianConstraint where available, otherwise a stiff spring to the closest point of the needle polyline, recomputed every step).
Alternate entering and leaving puncture points; optionally add points inside the volume every Volumetric Spacing along the needle.
While punctured, turn off the needle's collision with that body near its tip and around puncture points (collision-group filtering), or the contact pushes the needle back out.
When the needle's back end passes a puncture point, the point is released, unless a thread continues behind the needle (9.4).
9.3 Per-target settings
Fixation stiffness, sliding friction (forward and backward), Puncturing Tolerance (degrees), Add Points Inside Volume and spacing, Distortion Threshold (release when the tissue around a point stretches beyond it), Can Be Pulled Out.

9.4 Thread
A checkbox Thread on the needle with Length, Radius, Segment and stiffness settings:

In SOFA a beam or Cosserat rod continuing from the needle's back end (BeamAdapter's WireRestShape + AdaptiveBeamForceFieldAndMass, or BeamFEMForceField on Rigid3d frames), with gravity, attached rigidly to the needle's back end.
Puncture points slide from the needle onto the thread and stay: the stitch holds once the needle is out.
Shown by a tube mesh child of the needle, rewritten every frame, put back by Stop.
Thread-to-tissue collision is a later milestone.
9.5 Stitch mode (click entry, click exit)
A Stitch toggle button in the needle's panel, pressed while the mode runs (modal operator):

First left click on a target tissue: entry (a marker circle). Then a line follows the cursor over the tissue: yellow when the exit would be valid, red when it would be refused.
Second click: exit. Clicks elsewhere pass to Blender. Esc, right click or the button end the mode.
Straight needle: aim from entry to exit and push along the line, from a short approach before the entry until the needle's back end is past the exit.
Curved needle: lay the arc through both points with its centre above the surface (along the clicked normals) so it dips under the tissue; refuse when the points are more than twice the curve radius apart. Turn the needle about its centre until its back end is past the exit.
Stitch Speed (mm/s of simulated time) is live-tunable.
10. Debug tab
Draw collision models, contact points, fixation points and targets, puncture points, the tet mesh (wireframe, colours per body), and stretch (element strain as a colour).
A frame-time readout (SOFA step, transfer, Blender write).
A Dump scene button writing the generated SOFA scene as a Python scene file for running in runSofa, the first thing to attach to a bug report.
11. UI layout
Four sidebar tabs, each starting with a bar of tab buttons and Play/Pause/Stop:

Sim: Bodies list, the active body's sections (Material, Collisions, Fixations, Cutting, Grasping, Puncturing), Simulation settings.
Tools: Quick Tools, Tissue Tool, the selected tool's settings.
Debug: section 10.
Setup: backend (in-process or server, paths, version check), defaults.
Follow these rules: settings read at Play are disabled while playing; long labels go on their own line; every problem is shown next to the thing it concerns, with the reason.

12. Engineering rules for the agent
Python 3.11+ (Blender's), numpy only for heavy arrays; no per-vertex Python loops on the hot path.
Repository layout: sofablend/ (the add-on), server/ (out-of-process backend), tests/.
One module per concern; settings in props.py; SOFA graph construction in scene_build.py, never in UI code.
Every feature gets a headless test that builds a small scene (a 20 × 20 × 4 mm flap of tets fixed at two ends works for most), plays a number of frames, asserts on positions or events, and checks Stop restores everything. Draw panels in tests (call panel.draw with a recording layout) to catch UI errors.
CI: GitHub Actions on Windows and Linux runners, download Blender (LTS) and a SOFA binary release, run all tests headless, publish the report.
Comments describe the present state, never history. Keep a README per feature as you build it.
Pitfalls already known from building a similar tool
Hidden objects are not evaluated: an object with hide_viewport keeps a stale matrix_world. Compute a child's world matrix from its parent's (parent.matrix_world @ child.matrix_parent_inverse @ child.matrix_basis).
Headless tests: after setting obj.location, call bpy.context.view_layer.update() before reading matrix_world.
Watertight meshes for any distance-field or inside/outside test; build tool meshes as closed manifolds and check them in tests.
Tube meshes along curves twist unless ring frames are carried along by parallel transport.
Target pickers must use the body's effective type; test with the default type value, not only with an explicit one.
Puncturing that silently does nothing is usually a missing piece on the tissue side, not on the needle: log every precondition (target has a surface, is puncturable, tip moving forward, angle within tolerance) at debug level so a silent skip has a reason.
Registering data copy-back or callbacks twice tends to corrupt state in native engines: register once per Play.
13. Milestones
One case end to end: a soft flap (user-provided tets) fixed at both ends, a sphere quick collider pushing it, Play/Pause/Stop with exact reset, the out-of-process backend, one headless test, CI green, demo video on the shareable link.
Bodies list with manual types, render mesh mapping, material and collision settings, rigid bodies, tetrahedralise button.
Tissue Tool (grab, collide), grasper.
Cutting (blade, Tissue Tool cut) and melting.
Needle: puncturing, per-target settings, debug drawing of puncture points.
Stitch mode (straight and curved).
Thread and suturing; thread collision.
Sheets, fluid (optional).
Each milestone ends with its tests, README section and a short demo.

14. Acceptance tests (minimum)
Test	Pass when
Flap under gravity	sags, symmetric, stays fixed at its ends; Stop restores vertices exactly
Sphere collider	pushes the flap, no tunnelling at the default time step
Grab	grabbed vertices follow the cursor within tolerance; release lets the flap recover
Blade cut	tets along the sweep removed, render mesh updated, no NaN
Needle straight	passing through a puncturable flap creates entering and leaving points; not puncturable creates none
Stitch curved	the arc meets both clicked points; the needle's back end ends past the exit
Thread	after a stitch with a thread, puncture points remain and hold the flap when pulled
Stop	every object, mesh and tool back to its pre-Play state
