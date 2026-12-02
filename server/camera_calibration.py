"""Validate measured RGB calibration before advertising it to a planner."""
from copy import deepcopy
import math

import numpy as np


def measured_calibration(camera, *, image_size=None, time_s=None):
    metadata = camera.get('calibration') or {}
    if metadata.get('status') != 'valid':
        return None
    intrinsic = np.asarray(camera.get('intrinsic_K'), dtype=float)
    extrinsic = np.asarray(camera.get('T_world_camera'), dtype=float)
    if (intrinsic.shape != (3, 3) or extrinsic.shape != (4, 4)
            or not np.isfinite(intrinsic).all() or not np.isfinite(extrinsic).all()
            or min(intrinsic[0, 0], intrinsic[1, 1]) <= 0
            or not np.allclose(intrinsic[2], [0, 0, 1])
            or not np.allclose(extrinsic[3], [0, 0, 0, 1])
            or not np.allclose(extrinsic[:3, :3].T @ extrinsic[:3, :3], np.eye(3), atol=1e-6)
            or not np.isclose(np.linalg.det(extrinsic[:3, :3]), 1., atol=1e-6)):
        raise ValueError('Camera calibration matrices are invalid')
    if (metadata.get('source') != 'render_projection'
            or metadata.get('camera_axes') != 'ros_optical'
            or metadata.get('frame') != 'world' or metadata.get('units') != 'metres'
            or metadata.get('pixel_coordinates') != 'integer_pixel_centers'):
        raise ValueError('Camera calibration coordinate convention is unverified')
    size = (camera.get('height'), camera.get('width'))
    if (any(type(v) is not int or v <= 0 for v in size)
            or tuple(metadata.get('render_resolution', ())) != tuple(reversed(size))
            or image_size is not None and tuple(image_size) != size):
        raise ValueError('Camera calibration does not match the RGB image grid')
    stamp = camera.get('time')
    if time_s is not None and (type(stamp) not in (int, float) or not math.isfinite(stamp)
                               or not math.isclose(stamp, time_s, rel_tol=0, abs_tol=1e-8)):
        raise ValueError('Camera calibration and observation timestamps differ')
    return intrinsic.copy(), extrinsic.copy(), deepcopy(metadata)
