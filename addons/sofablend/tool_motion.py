# SPDX-License-Identifier: GPL-3.0-or-later
import bpy
import numpy as np


TAKE_TAG = "sofablend_tool_take"


def can_record(obj):
    animation = obj.animation_data
    return obj.is_editable and (animation is None or (
        not animation.drivers and not animation.nla_tracks
        and (animation.action is None or animation.action.get(TAKE_TAG, False))
    ))


class ToolTrack:
    def __init__(self, obj):
        self.obj = obj
        rotation = {
            "QUATERNION": "rotation_quaternion",
            "AXIS_ANGLE": "rotation_axis_angle",
        }.get(obj.rotation_mode, "rotation_euler")
        self.paths = ("location", rotation, "scale")
        self.samples = []
        self.capture()

    def capture(self):
        self.pose = tuple(tuple(getattr(self.obj, path)) for path in self.paths)
        if self.samples and self.paths[1] == "rotation_quaternion":
            rotation = self.pose[1]
            previous = self.samples[-1][1][1]
            if sum(a * b for a, b in zip(rotation, previous, strict=True)) < 0:
                self.pose = self.pose[0], tuple(-value for value in rotation), self.pose[2]

    def sample(self, frame):
        self.samples.append((frame, self.pose))

    def create_action(self):
        if not can_record(self.obj) or not any(pose != self.samples[0][1] for _, pose in self.samples):
            return None
        action = bpy.data.actions.new(f"SOFA Take | {self.obj.name}")
        try:
            action[TAKE_TAG] = True
            slot = action.slots.new(id_type="OBJECT", name=self.obj.name)
            strip = action.layers.new("Tool Motion").strips.new(type="KEYFRAME")
            curves = strip.channelbag(slot, ensure=True).fcurves
            frames = [frame for frame, _ in self.samples]
            for path_index, path in enumerate(self.paths):
                values = np.asarray([pose[path_index] for _, pose in self.samples], dtype=np.float32)
                for index, component in enumerate(values.T):
                    curve = curves.new(path, index=index)
                    keys = curve.keyframe_points
                    keys.add(len(frames))
                    keys.foreach_set("co", np.column_stack((frames, component)).astype(np.float32).ravel())
                    for key in keys:
                        key.interpolation = "LINEAR"
                    curve.update()
            return action, slot
        except Exception:
            bpy.data.actions.remove(action)
            raise


def start_tracks(solver):
    interaction = solver.interaction
    tools = dict.fromkeys((*solver.collider_transforms, *interaction.cutters, *interaction.graspers,
                           *(jaw for jaws in interaction.jaws.values() for jaw in jaws)))
    return [ToolTrack(obj) for obj in tools if can_record(obj)]


def attach_actions(tracks):
    pending = []
    try:
        for track in tracks:
            result = track.create_action()
            if result is not None:
                action, slot = result
                obj = track.obj
                animation = obj.animation_data
                old = animation.action if animation else None
                old_slot = animation.action_slot if animation else None
                pending.append((obj, animation, old, old_slot, action, slot))
        for obj, _, _, _, action, slot in pending:
            animation = obj.animation_data_create()
            animation.action = action
            animation.action_slot = slot
    except Exception:
        for obj, previous, old, old_slot, action, _ in reversed(pending):
            animation = obj.animation_data
            if animation is not None and animation.action == action:
                if previous is None:
                    obj.animation_data_clear()
                else:
                    animation.action = old
                    if old_slot is not None:
                        animation.action_slot = old_slot
            bpy.data.actions.remove(action)
        raise
    for _, _, old, _, _, _ in pending:
        if old is not None:
            old.use_fake_user = True
    return len(pending)
