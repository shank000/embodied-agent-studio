"""Common data and validation for named simulation video tracks."""
import re


MAX_VIDEO_VIEWS = 6


def video_camera_names(names):
    if not isinstance(names, (list, tuple)):
        return ()
    valid = []
    seen = set()
    for name in names:
        if (isinstance(name, str) and re.fullmatch(r'[A-Za-z0-9_-]{1,64}', name)
                and name.casefold() not in seen):
            seen.add(name.casefold())
            valid.append(name)
        if len(valid) == MAX_VIDEO_VIEWS:
            break
    return tuple(valid)


def render_video_views(simulation, names):
    """Normalize backend camera errors without stopping the run."""
    try:
        result = simulation.render_video_views()
        if not isinstance(result, dict):
            raise ValueError('仿真视频视角须返回相机图像映射。')
    except Exception as exc:
        return dict.fromkeys(names, exc)
    views = {}
    for name in names:
        value = result.get(name)
        views[name] = value if value is not None else ValueError('仿真未返回此视角的图像。')
    return views
