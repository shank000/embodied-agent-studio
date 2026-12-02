"""Explicit image profile for the isolated Isaac Sim 6.2 research runtimes.

Rendering only: never changes scene geometry, dynamics or task evaluation.
The profile is recorded because its observations differ from benchmark defaults.
"""

SETTINGS = {
    '/rtx/rendermode': 'PathTracing',
    '/rtx/post/aa/op': 1,
    '/rtx-transient/dldenoiser/enabled': False,
    '/rtx/pathtracing/spp': 16,
    '/rtx/pathtracing/totalSpp': 64,
    '/rtx/pathtracing/clampSpp': 64,
    '/rtx/pathtracing/optixDenoiser/enabled': True,
}


def apply_profile():
    import carb
    settings = carb.settings.get_settings()
    for key, value in SETTINGS.items():
        settings.set(key, value)
    return describe_profile()


def describe_profile():
    import carb
    settings = carb.settings.get_settings()
    return {'id': 'isaac62-path16-optix-v1', 'benchmark_equivalent': False,
            'settings': {key: settings.get(key) for key in SETTINGS}}
