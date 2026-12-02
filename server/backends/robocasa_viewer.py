"""Human-only camera renderer, separate from all policy observation cameras."""
import numpy as np


class KitchenViewer:
    width, height = 1280, 800

    def __init__(self, simulation):
        import mujoco
        self.mujoco = mujoco
        self.renderer = None
        model = simulation.sim.model._model
        # Context allocations are local to this renderer. Restore the model's
        # visual settings before another observation is produced.
        old = (model.vis.global_.offwidth, model.vis.global_.offheight,
               model.vis.quality.offsamples, model.vis.quality.shadowsize)
        try:
            model.vis.global_.offwidth = max(old[0], self.width)
            model.vis.global_.offheight = max(old[1], self.height)
            model.vis.quality.offsamples = 4
            model.vis.quality.shadowsize = 4096
            self.renderer = mujoco.Renderer(model, height=self.height, width=self.width)
        finally:
            (model.vis.global_.offwidth, model.vis.global_.offheight,
             model.vis.quality.offsamples, model.vis.quality.shadowsize) = old
        self.camera = mujoco.MjvCamera()
        mujoco.mjv_defaultCamera(self.camera)
        self.option = mujoco.MjvOption()
        # robosuite uses group 0 for colored collision proxies and group 1
        # for textured visual meshes. Do not draw both over one another.
        self.option.geomgroup[0] = False
        self.option.sitegroup[:] = False

    def render(self, simulation):
        self.camera.type = self.mujoco.mjtCamera.mjCAMERA_FREE
        self.camera.lookat[:] = simulation.lookat
        self.camera.distance = simulation.distance
        self.camera.azimuth = simulation.azimuth
        self.camera.elevation = simulation.elevation
        self.renderer.update_scene(simulation.sim.data._data, camera=self.camera, scene_option=self.option)
        scene = self.renderer.scene
        if simulation.view == 'overview':
            for camera in scene.camera:
                camera.frustum_top *= 1.25
                camera.frustum_bottom *= 1.25
        scene.flags[self.mujoco.mjtRndFlag.mjRND_SHADOW] = True
        scene.flags[self.mujoco.mjtRndFlag.mjRND_REFLECTION] = True
        # Adjust scene lights after update_scene: these never enter the native
        # model, physics, checkpoint, or the agent's front/side/wrist images.
        for light in scene.lights[:scene.nlight]:
            light.ambient[:] = np.maximum(light.ambient, .18)
            light.diffuse[:] = np.minimum(light.diffuse * 1.08, .85)
        return self.renderer.render().copy()

    def close(self):
        if self.renderer is not None:
            self.renderer.close()
            self.renderer = None
