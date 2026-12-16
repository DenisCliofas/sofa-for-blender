# SOFA for Blender user guide

Follow the [runtime setup guide](install-runtime.md) first. The demo flap is 20 × 20 × 4 mm and is fixed at both ends.

For Linux or macOS, follow the platform-specific [SOFA 26.06.00 dependency instructions](https://github.com/sofa-framework/sofa/releases/tag/v26.06.00#required-dependencies-). Use a SOFA build with SofaPython3 and the matching external Python version. In Blender’s add-on preferences, set **SOFA Runtime** to **Custom**, select the extracted SOFA folder and the Python executable with the installed dependencies, and click **Check SOFA Runtime**.

**Automatic** mode detects the runtime installed by the setup script. For development, you can set `SOFA_ROOT` to the extracted SOFA folder and `SOFABLEND_PYTHON` to the external Python executable before starting Blender.

## Optional features

The starter demo, standard cuts, and timeline recording use the core setup. For optional features, use the same external Python environment you selected in Blender.

- [Generate a tet mesh](#generate-a-tet-mesh) with fTetWild through `pytetwild`.
- [Import a Gmsh tet mesh](#import-a-gmsh-tet-mesh) with the Gmsh Python package.
- [Refine a cut during Play](#refined-cuts-during-play) with a compatible MeshRefinement plugin.

## Grab and poke tissue

Press **Play**, then activate **SOFA → Tools → Tissue Tool** or press **Ctrl+T** over the 3D Viewport. Choose **Grab** or **Poke** in the Tools panel, or switch modes with **Ctrl+Wheel**. Adjust the radius with **Shift+Wheel**.

- **Grab** pulls nearby surface vertices with springs. Hold the left mouse button on the tissue and drag in the view plane. Release to let go, or middle-click while dragging to pin the grip at its current position. **Backspace** clears the temporary grip pins.
- **Poke** presses the surface with a spherical probe while you hold the left mouse button. Release to remove the probe.

Press **Esc** to exit the tool. For a particular body, set **Sim → Grasping → Graspable** to control grabbing and grasping. Poke uses the body's collision setting.

## Use the grasper

Choose **SOFA → Tools → Add Tools → Add Grasper** to create a grasper with two hinged arms at the 3D cursor. With the grasper selected, press **G** to move, **R** to rotate, or **S** to scale. While the transform is active, scroll up to close the jaws or down to open them. **Closed** in Tools controls the same jaw state. During Play the closed jaws use grip springs to hold graspable vertices. The open jaws collide at their tips. **Grip Stiffness (N/m)** controls the springs used by Grab and the grasper.

To update an existing grasper, select it and click **Upgrade Grasper Shape** in Tools before Play.

On the demo flap, close the jaws over the centre and lift along Z. Open the jaws to let the flap recover. **Stop** restores the tool and mesh state.

## Cut and melt tissue

On a deforming body, Blender keeps the existing material and UV maps while SOFA moves the vertices. On Play, the add-on also anchors standard Generated and local Object texture coordinates to the rest pose. It adds a **SOFA Rest** shader node group where needed, including on the assigned cut material. The group falls back to the original coordinates on meshes without SOFA rest data, so shared materials still work there. UV mapping, projections tied to another object, and explicit world-space coordinates continue to use their authored mappings.

Set **Sim → Cutting → Cut Surface Material** to shade newly exposed tissue. An empty field uses the red **SOFA Cut Interior** material. Topology changes project the original material assignments and UVs onto the remaining exterior. The exposed faces get projected UVs and smooth normals, with a sharp shading edge where they meet the exterior. **Record Live** stores this appearance for timeline playback. Use UV map names made of ASCII letters, digits, and underscores, beginning with a letter or underscore, for USD playback.

For a box-projected image, set **Image Texture → Projection** to **Box**. Play supplies rest coordinates automatically if the Vector input is unconnected or comes from Generated or local Object coordinates. To set the repeat size in physical units, feed the `sofa_rest_position` geometry attribute through a **Mapping** node. Its coordinates are in metres, so a Mapping scale of `1000` repeats the image every 1 mm. For a custom triplanar shader, use the XY, XZ, and YZ pairs from `sofa_rest_position` and blend using the absolute Z, Y, and X components of `sofa_rest_normal`, normalized so the weights add to one. The built-in Box projection can still change its blend as the surface bends. New live recordings carry the rest attributes through topology changes.

Before **Play**, select a soft body in **SOFA → Sim** and enable **Cutting → Cuttable**. The demo flap has this enabled automatically.

- **Tissue Tool → Cut** draws a red stroke. Start on the tissue or in empty viewport space, drag across a cuttable body, and release. The first cuttable surface the stroke crosses sets the target and the starting plane. Set **Cut Depth (mm)** along the view with **Shift+Wheel** or the Tools panel.
- **Add Blade** creates a tool with its cutting edge along local X. Select it, enable **Active** in Tools, and sweep the edge through the tissue during **Play**.
- **Add Melting Sphere** creates a tool with an editable **Radius (mm)**. Enable **Active** during **Play** to remove tetrahedra that intersect the sphere. Scale the sphere uniformly if you resize it in the viewport.

The preview removes whole tetrahedra, so a finer tet mesh gives a finer cut. Once a body is cut, its temporary display mesh shows the remaining tetrahedral boundary, including newly exposed faces. Smooth-shaded surfaces keep smooth shading, with split normals at steep edges. **Stop** restores the authored meshes, their UVs and other attributes, and the tool transforms.

### Try a refined cut

In Object Mode with playback stopped, select a soft body in **SOFA → Sim**, open **Cutting**, and click **Preview Refined Cut**. Choose the world axis perpendicular to the cutting plane and its position across the body. The operator places a separate tetrahedral mesh beside the original and highlights the new cut faces in red. **Preview Gap** separates the halves when the plane cuts all the way through.

### Refined cuts during Play

Enable **Cuttable** and turn off **Self Collision** on the target body before Play. Start playback, activate **Tools → Tissue Tool → Cut**, and set **Cut Method** to **Refined (MeshRefinement)**. Drag a straight stroke across the tissue and release. The worker subdivides the moving tetrahedral mesh along the cut plane, then simulation resumes on the refined mesh. The viewport stays responsive while the worker processes the cut. A cut that would displace a fixed or attached vertex is rejected.

**Remove Tetrahedra** is the default Cut Method. The Blade and Melting Sphere tools use whole-tetrahedron removal. **Stop** restores the original surfaces and tetrahedral mesh.

Both refined-cut options use the [MeshRefinement plugin](https://github.com/InfinyTech3D/MeshRefinement) and its `TetrahedronCuttingController` component. Install a build compatible with your SOFA release. Set `SOFABLEND_MESHREFINEMENT` to the full library path before starting Blender.

## Try straight-needle puncture

In **SOFA → Sim → Puncturing**, enable **Puncturable** on the target body. Place the 3D cursor above the tissue and choose **SOFA → Tools → Add Needle**. The tip is at the object origin and points along local −Z. Press **Play** and advance the needle tip first through the tissue. Turn on **Debug** to show yellow entry points and blue exit points.

The puncture points follow the deforming surface and use springs to follow sideways needle movement. Move the needle back out to release them. Adjust **Puncture Tolerance** and **Needle Grip** per body before Play.

### Stitch mode

Select a needle in **SOFA → Tools**. Before Play, choose **Straight** or **Curved** and set **Radius** for shaft thickness, **Length** along the shaft, and **Curve Radius** for a curved needle. Press **Play**, click **Stitch**, then click the entry and exit points on puncturable tissue. Yellow previews a valid path. Red indicates that the path exceeds the curve radius or puncture angle limits. The needle follows the path until its shaft clears the exit. Change **mm/s** to adjust the speed during playback. Press **Esc** to cancel automatic movement.

On the demo flap, use a curved needle and click about 5 mm to each side of the centre. A straight stitch needs a line that enters through one surface and exits through another. This step drives needle motion and punctures. Suture thread and pre-puncture contact are later work.

## Bake SOFA to the Blender timeline

1. Set Blender's scene start and end frames and frame rate. Animate a collider with keyframes or bake its Blender rigid-body motion. Add it to SOFA as a rigid mesh body or use a SOFA quick collider.
2. Stop live SOFA playback. In **SOFA → Timeline**, choose **Cache Directory** and click **Bake Timeline**. The default folder is `sofablend-cache` beside the saved Blender file. An absolute folder also works for an unsaved scene.
3. Use Blender's own timeline to play, scrub, or render. Keep the generated `.mdd` files with the Blender file. Re-bake after changing the collider animation or SOFA settings.

The bake reads evaluated Blender poses at each frame and subdivides the frame interval using the SOFA **Time Step** as a maximum. It leaves the source mesh intact and places a native Mesh Cache modifier ahead of other modifiers. **Esc** cancels a bake and preserves any previous cache. **Remove Timeline Cache** removes the modifiers and retains the files. Live SOFA Play temporarily hides the baked viewport deformation.

Timeline baking supports fixed-topology meshes and one-way coupling from Blender collider motion to SOFA tissue. Keep topology-changing cutting tools inactive during the bake.

### Record a live cut

1. Save the Blender file or choose an absolute **Cache Directory**. Put Blender's playhead where the recording should start.
2. In **SOFA → Timeline**, click **Record Live**. This starts or joins live Play. Use the Tissue Tool, Blade, or Melting Sphere as usual.
3. Click **Finish Recording** in Timeline or **Finish** in the playback controls to return to the start of the take. Use Blender's timeline to scrub, play, or render it. Finish the take before saving the Blender file, and keep the generated `recording.usda` with it. **Cancel Recording** discards the take.

The recording samples the SOFA meshes in simulation time, including geometry created by cuts. Blender plays it through a native Mesh Sequence Cache modifier while the original mesh stays editable. A completed take replaces the active SOFA cache on the recorded meshes. The cache contains geometry, including the new cut faces. Surface attributes such as UVs on those faces and editable tool commands are outside the recording.

The recording also captures corner normals for smooth-shaded meshes so cut surfaces keep their shading on timeline playback.

Enable **Record Tool Motion** before starting a take to save motion from colliders, blades, melting spheres, graspers, and needles as editable Blender Actions. The recorder samples location, rotation, and scale as each physics update starts. Tools with an existing Blender Action, NLA tracks, or drivers keep their animation. Rerecording a SOFA Action archives the previous take in Blender's Action list. The mouse-driven Tissue Tool produces mesh deformation in the recording.

### Move a project with its SOFA caches

With playback stopped and the project saved, choose **SOFA → Timeline → Collect Cache Files**, then save the project again. Blender copies externally stored SOFA caches into `sofablend-cache` beside the `.blend` and updates their paths. Copy or move the `.blend` and the `sofablend-cache` folder together. Tool Actions travel in the `.blend`; a project may still have its own other linked assets.

## Bodies, materials, and collisions

In **Sim**, select a mesh in the viewport and click **+**. The selected mesh becomes the render mesh, and a single child with a `tets` property is picked up as the simulation mesh. The body list uses the object's name and stores direct references to its meshes. A generated tet mesh goes in an existing collection of the render object and is parented to it. The add-on uses the **(SOFA)** suffix on the demo and Quick Tools collections it creates.

To add a collection, make it active in the Outliner and use **Sim → Advanced Mesh Setup → Add Active Collection**. The add-on looks for a render mesh with a tet child first. It can also assign a single surface and a single tet mesh from the collection. Use **Advanced Mesh Setup** to choose manually if there are multiple possible matches. Choose the body type in the list.

- **Soft Body** uses a tetrahedral simulation mesh. Choose it explicitly with **Tet Mesh**, or leave that field empty if the collection contains one mesh with a `tets` property. The property holds flattened vertex-index groups of four, for example `[0, 1, 2, 3, 1, 2, 3, 4]`. SOFA derives the collision surface from the tets. An optional **Render Mesh** in the same collection follows the simulation through SOFA's barycentric mapping and keeps its own faces, UVs, and materials. Simulation and render meshes need single-user data in Object Mode without shape keys. To pin vertices, assign them positive weights in a tet mesh vertex group with a name starting with `FIX_`.
- **Rigid Body** uses the mesh objects in the collection as kinematic colliders. The collider follows each object's world translation and rotation during Play. Mesh shape and scale are captured from base geometry at Play. Stop restores the transforms.
- **Ignored** skips the collection.

Set the scene unit scale to match your mesh. **Material** exposes Young's modulus, Poisson ratio, density, and mass and stiffness damping. **Collisions** toggles collisions per body and sets contact offset, with self-collision available for soft bodies. **Physics → Contact** holds the shared alarm distance, contact distance, and friction coefficient. These values are read at Play.

Under **SOFA → Tools**, add a collider at the 3D cursor before Play. Select it to edit its settings.

- **Capsule Collider** follows local Z. Set **Radius**, **Straight Length** between the rounded ends, and **Contact Offset** before Play. It uses the same frictional mesh contacts as other rigid colliders.
- **Plane Collider** acts as an infinite floor or wall for soft bodies with collisions enabled. The arrow shows local +Z, the direction the plane pushes. Scale the Blender object to resize its viewport outline. The infinite plane uses its own **Stiffness** setting and SOFA's one-sided force field.

Move or rotate either collider during Play. **Stop** restores its original transform.

### Generate a tet mesh

Select a closed, consistently oriented mesh in **Object Mode**. In the 3D Viewport, press **N**, open **SOFA → Sim**, and click **+** to add it as a Soft Body. Open the selected body's **Tetrahedralization** section and click **Generate Tet Mesh**. The default cube is a quick way to try it. The original remains the visible render mesh, and the add-on creates a hidden simulation mesh alongside it. You can reveal the generated mesh with the eye icon in the Outliner. Blender waits for the meshing worker to finish.

Change **Target Edge (%)** and click **Generate Tet Mesh** again to rebuild. Smaller percentages target finer tets and increase solver work. Previous tet meshes are kept with their vertex groups and edits.

This command uses fTetWild through [pytetwild](https://pypi.org/project/pytetwild/). Install it in the configured SOFA Python environment before generating tets.

```powershell
& "$env:USERPROFILE\sofablend-python\Scripts\python.exe" -m pip install 'pytetwild[all]==0.4.2'
```

### Pin vertices

Stop the simulation and select the Soft Body in **Sim**. Open **Fixations → Edit Pins** to reveal the tet mesh and enter vertex selection mode. Select the vertices you want to anchor and click **Pin Selected**, then **Done Editing Pins**. On Play, SOFA keeps those vertices at their starting positions while the rest of the body deforms.

**Pin Selected** adds vertices to `FIX_Pins`. **Unpin Selected** removes them from all `FIX_` groups. Existing fixation groups work alongside these controls. Use vertex selection to edit pins and keep the tet topology intact. Regenerating the tet mesh creates a new topology with its own groups.

### Attach two soft bodies

In **Fixations → Edit Pins**, select the vertices at the join on the first tet mesh, enter an **Attachment Name**, and click **Mark Attachment**. Do the same on the second Soft Body with the same name and the same number of nearby vertices. Each name joins one pair of bodies. Use different names for separate joins.

At Play, the add-on pairs the marked vertices by proximity. SOFA keeps the starting offset of each pair through a bilateral constraint. Keep matching vertices close together for a seam. Marked vertices use `ATTACH_<name>` groups. The **Clear Selected** button removes the selection from the named attachment group.

### Import a Gmsh tet mesh

For CAD geometry or local refinement, generate a 3D mesh in [Gmsh](https://gmsh.info/doc/texinfo/gmsh.html) and export a `.msh` file with first-order, four-node tetrahedra. MSH 4.1 is recommended for overlapping physical groups. In Blender, use **SOFA → Sim → Import Existing Tet Mesh → Import Gmsh Mesh** and choose the file's units. For example, choose **Millimetres** if a source coordinate of 20 means 20 mm. **Scene Units** imports coordinates directly as Blender units with Z up.

- **New Soft Body** adds a visible tet mesh to the active collection and registers it as a body. **Active Soft Body** assigns the imported tets to the selected body and keeps its current render mesh and material settings. Align the render mesh and volume in world space before importing.
- **Gmsh Volume Groups** lists imported volume names and counts. The tet indices for each group are stored in the simulation object's `gmsh_physical_regions` property, including overlapping groups. The current SOFA material settings apply to the whole body.
- Surface elements are skipped and SOFA derives the surface from the tetrahedra. Include all desired volumes when exporting from Gmsh, since its export options can omit volumes outside physical groups. If generating meshes is unavailable, the included [sample mesh](../tests/fixtures/gmsh_tagged.msh) is a small sample you can import.

The importer uses the Gmsh SDK. Install it in the configured SOFA Python environment before importing a `.msh` file.

```powershell
& "$env:USERPROFILE\sofablend-python\Scripts\python.exe" -m pip install gmsh==4.15.2
```

Keep simulation objects in Object Mode while the preview is active. Saving, switching files, or undoing stops the preview so the file keeps the rest geometry. A selected sphere has **Radius (mm)** and **Contact Offset (mm)** in **Tools**. The radius field scales the Blender sphere uniformly. You can also resize it with Blender's scale controls. For mesh colliders, scale the mesh to the desired shape and dimensions. Stop before changing collider sizes or offsets. Translation and rotation follow Blender during Play.

## Preview performance

Toggle **Debug** with the terminal icon beside **Timeline**. The section stays visible while you switch tabs, so you can monitor live timings while using the Tissue Tool. It shows the update time alongside its simulated time budget and breaks out tool preparation, SOFA compute, transfer and waiting, Blender mesh writes, and cache recording when active. Both friction-contact modes also show the highest constraint iteration count. The time budget equals **Time Step × Steps per Update**. During live Play, Blender can process viewport input while SOFA solves. The transfer and waiting measurement includes the time until Blender collects the worker reply. Pause lets the current physics update finish, and finishing a recording saves through the last completed sample.

Soft bodies that start with at least 10,000 tetrahedra use SOFA's fast corotational FEM when the runtime provides it. If SOFA includes METIS, these bodies also use it to reorder the sparse solver matrix. The chosen methods stay in use after cuts.

After a simulation failure, use **Debug → Copy Last Error** to capture the error, the last completed step count, and tool activity during the failed update. If SOFA returned invalid coordinates, the report identifies the affected mesh and the first invalid vertex index. Include the report and the steps that led to the error when filing an issue.

- **CG + Penalty Contact** is the default in **Physics → Solver**. It pairs `CGLinearSolver` with `PenalityContactForceField`, as in the SofaUnity CPU Liver Cut scene. **Contact Stiffness** is SOFA's `contactStiffness` per collision model, with a default of `10`. The default **Time Step** is `0.030` s with `1` **Step per Update**.
- **CG + Friction Contact** uses `FrictionContactConstraint` with **Contact Friction** set to `0.30`. Choose **Sparse LDL + Friction Contact** for attachments or refined cuts that fail validation in a CG mode. The previously tested Sparse LDL setup uses `0.006` s and `2` steps per update.
- **Physics → Contact Solver** exposes **Max Iterations** and **Tolerance (10^n)** in the two constraint modes. A lower cap or looser tolerance can reduce contact accuracy. Stop and start the preview to apply solver changes.

Fast sphere and Tissue Tool probe motion near a soft body automatically gets extra collision steps within the same simulated interval. For other colliders, **Time Step** `0.004 s` with **Steps per Update** `3` samples motion three times over 12 ms of simulated time. If you see shallow penetration, try a small **Contact Offset**. For the supplied flap, `0.25 mm` is a starting point. The offset adds visible clearance. **Contact Distance** sets the target separation and **Alarm Distance** sets the search margin. The CG modes default to `0.50 mm` and `0.80 mm`, using the values from the [SofaUnity liver scene](https://github.com/InfinyTech3D/SofaUnity/blob/main/Scenes/SofaScenes/liver-HD.scn) in the add-on's millimetre units. Sparse LDL defaults to `0.10 mm` and `0.50 mm`. Explicit distances carry across solver modes. Use **Debug → Peak constraint iterations** to see whether the iteration cap is being reached before increasing it.

**Sim → Material → Rayleigh Stiffness** defaults to `0.045` to reduce elastic ringing after contact. Files with a custom value keep it. Higher damping also slows elastic recovery when you release a tool.

## Development

`addons/sofablend/` is the add-on source. Its `server/` subfolder runs as a separate SOFA worker under external Python. Blender sends scene and step commands over loopback and reads vertex positions from a memory-mapped file. The tests are configured for Windows and Linux in GitHub Actions.

### Load the source through Script Directories

1. If you enabled **SOFA for Blender** from the ZIP or a local extension repository, disable that copy under **Edit → Preferences → Add-ons**.
2. Open **Edit → Preferences → File Paths → Script Directories**, click **+**, and select the root directory of your clone. Blender scans its `addons` subfolder.
3. Save preferences and restart Blender. Under **Add-ons**, enable and expand **SOFA for Blender**. Configure the [SOFA runtime](../README.md#sofa-runtime), then save preferences again.

Blender now imports the workspace files directly. After an edit, save your scene and restart Blender to reload all Python modules. Build the ZIP when you need a distributable package.

### Run the headless test

```powershell
$env:SOFA_ROOT = (Resolve-Path '.local/sofa/SOFA_v26.06.00_Win64').Path
$env:SOFABLEND_PYTHON = (Resolve-Path '.local/sofa-python/Scripts/python.exe').Path
blender --background --factory-startup --python-exit-code 1 --python tests/test_flap.py
blender --background --factory-startup --python-exit-code 1 --python tests/test_colliders.py
blender --background --factory-startup --python-exit-code 1 --python tests/test_needle.py
blender --background --factory-startup --python-exit-code 1 --python tests/test_timeline.py
blender --background --factory-startup --python-exit-code 1 --python tests/test_recording.py
blender --background --factory-startup --python-exit-code 1 --python tests/test_bodies.py
blender --background --factory-startup --python-exit-code 1 --python tests/test_gmsh.py
blender --background --factory-startup --python-exit-code 1 --python tests/test_interaction.py
blender --background --factory-startup --python-exit-code 1 --python tests/test_cutting.py
blender --command extension build --source-dir addons/sofablend --output-dir dist
```

### Benchmark the preview

Run the flap benchmark with the same runtime setup as the headless tests. It reports median and 95th-percentile update times for free motion, sphere contact, and motion after a cut, along with the time of the cut itself. Add `-- --dense` for the 12,288-tetrahedron flap. Add `--live` after `--` to exercise the viewport timer and compare the longest callback in each update. The callback measures time spent inside the add-on, excluding Blender drawing.

```powershell
blender --background --factory-startup --python-exit-code 1 --python tests/benchmark_simulation.py
blender --background --factory-startup --python-exit-code 1 --python tests/benchmark_simulation.py -- --dense --live
```

The [design document](../instructions/design_document.md) describes subsequent milestones for puncturing and suturing.
