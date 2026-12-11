# SPDX-License-Identifier: GPL-3.0-or-later
import numpy as np


def object_to_sofa(coordinates, matrix, scale):
    transform = np.asarray(matrix, dtype=np.float64)
    return (coordinates @ transform[:3, :3].T + transform[:3, 3]) * scale


def sofa_to_object(coordinates, matrix, scale):
    inverse = np.linalg.inv(np.asarray(matrix, dtype=np.float64))
    return (coordinates / scale) @ inverse[:3, :3].T + inverse[:3, 3]
