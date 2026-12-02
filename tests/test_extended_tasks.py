"""Physical predicates, regressions, and actuator-only feasibility rollouts."""
import unittest
import numpy as np
import mujoco
from server.simulation import Simulation
from server.scenes import TaskEvaluator
from server.composite_scenes import SCENES
from server.control import tcp_pose
from tests.test_composite_tasks import reference_mover


def steps(sim, n=400):
    for _ in range(n): sim.step()


def transfer(sim, move, name, xy, height=.080):
    start = sim.data.body('block_'+name).xpos.copy()
    move([*start[:2], .25], 1., name+': approach')
    start = sim.data.body('block_'+name).xpos.copy()
    move([*start[:2], .025], 1., name+': descend')
    move(sim.data.site_xpos[sim.site_id].copy(), 0., name+': close')
    move([*start[:2], .25], 0., name+': lift')
    if sim.data.body('block_'+name).xpos[2] < .16: raise AssertionError(name+': grasp failed')
    move([*xy, .25], 0., name+': transfer')
    move([*xy, height], 0., name+': lower')
    move(sim.data.site_xpos[sim.site_id].copy(), 1., name+': release')
    move([*xy, .30], 1., name+': retreat')
    steps(sim)


def run_reference(sim):
    trace=[];steps(sim)
    move=reference_mover(sim,trace,target_tolerance=.010)
    task=sim.task_id
    if task=='spatial_swap':
        transfer(sim,move,'red',sim.data.geom('swap_buffer').xpos[:2].copy())
        transfer(sim,move,'blue',sim.data.geom('swap_left').xpos[:2].copy())
        transfer(sim,move,'red',sim.data.geom('swap_right').xpos[:2].copy())
    elif task=='stack_and_sort':
        transfer(sim,move,'yellow',sim.data.geom('tray_base').xpos[:2].copy(),.045)
        transfer(sim,move,'red',sim.data.body('block_blue').xpos[:2].copy(),.077)
    elif task=='drawer_store':
        initial=np.array(tcp_pose(sim.model,sim.data,sim.site_id)['quaternion_wxyz'])
        orientation=initial.copy()
        angled=reference_mover(sim,trace,orientation,target_tolerance=.012)
        handle=sim.data.geom('drawer_handle').xpos.copy()
        def turn(degrees):
            angle=np.deg2rad(degrees)/2
            mujoco.mju_mulQuat(orientation,np.array([np.cos(angle),np.sin(angle),0.,0.]),initial)
            angled(sim.data.site_xpos[sim.site_id].copy(),1.,'drawer: wrist')
        angled([handle[0],-.30,.42],1.,'drawer: approach above')
        for d in (30,60):turn(d)
        angled([handle[0],-.40,handle[2]],1.,'drawer: descend')
        angled(handle,1.,'drawer: approach')
        angled(sim.data.site_xpos[sim.site_id].copy(),0.,'drawer: grip')
        angled(handle+[0,-.195,0],0.,'drawer: open')
        steps(sim)
        if not sim.evaluator.graph.stages['opened']['satisfied']:raise AssertionError('drawer not opened')
        angled(sim.data.site_xpos[sim.site_id].copy(),1.,'drawer: release handle')
        angled([handle[0],-.40,.28],1.,'drawer: clear front')
        angled([handle[0],-.30,.42],1.,'drawer: clear above')
        for d in (30,0):turn(d)
        destination=sim.data.geom('drawer_bottom').xpos.copy()
        transfer(sim,move,'red',destination[:2]+[0,-.08],.160)
        if not sim.evaluator.graph.stages['loaded']['satisfied']:raise AssertionError('drawer not loaded')
        angled([handle[0],-.30,.42],1.,'drawer: close approach')
        for d in (30,60):turn(d)
        opened=sim.data.geom('drawer_handle').xpos.copy()
        angled([handle[0],-.40,opened[2]],1.,'drawer: close descend')
        angled(opened,1.,'drawer: handle')
        angled(sim.data.site_xpos[sim.site_id].copy(),0.,'drawer: grip again')
        angled(handle,0.,'drawer: close')
        steps(sim)
        angled(sim.data.site_xpos[sim.site_id].copy(),1.,'drawer: release')
        angled([*handle[:2],.22],1.,'drawer: lift clear')
        angled([handle[0],-.30,.42],1.,'drawer: final retreat')
    steps(sim,600)
    return trace


class ExtendedTaskTests(unittest.TestCase):
    def test_catalog_loads_multiple_seeds_without_initial_success(self):
        for scene in SCENES:
            for seed in (0,7,42,91):
                with self.subTest(scene=scene,seed=seed):
                    sim=Simulation(render=False,scene_id=scene,seed=seed)
                    try:
                        steps(sim)
                        self.assertFalse(sim.evaluator.success)
                        self.assertTrue(np.isfinite(sim.data.qpos).all())
                        self.assertFalse(sim.evaluator.graph.terminal_failure)
                    finally:sim.close()

    def test_target_positions_do_not_skip_the_required_buffer(self):
        sim=Simulation(render=False,scene_id='rearrangement')
        try:
            for name,target in [('red','swap_right'),('blue','swap_left')]:
                adr=int(sim.model.joint('block_'+name+'_joint').qposadr[0])
                sim.data.qpos[adr:adr+7]=[*sim.data.geom(target).xpos[:2],.024,1,0,0,0]
            mujoco.mj_forward(sim.model,sim.data);steps(sim,800)
            self.assertFalse(sim.evaluator.success)
            self.assertFalse(sim.evaluator.graph.stages['buffered']['satisfied'])
        finally:sim.close()

    def test_closed_drawer_and_object_without_opening_cannot_pass(self):
        sim=Simulation(render=False,scene_id='storage')
        try:
            adr=int(sim.model.joint('block_red_joint').qposadr[0])
            sim.data.qpos[adr:adr+7]=[.51,.01,.087,1,0,0,0]
            mujoco.mj_forward(sim.model,sim.data);steps(sim,600)
            self.assertFalse(sim.evaluator.success)
            self.assertFalse(sim.evaluator.graph.stages['opened']['satisfied'])
        finally:sim.close()

    def test_non_target_disturbance_is_terminal(self):
        sim=Simulation(render=False,scene_id='rearrangement')
        try:
            sim.data.joint('block_yellow_joint').qpos[0]+=.06
            mujoco.mj_forward(sim.model,sim.data);sim.evaluator.update(sim)
            self.assertTrue(sim.evaluator.graph.terminal_failure)
        finally:sim.close()

    def test_actuator_only_reference_and_checkpoint(self):
        for scene in SCENES:
            with self.subTest(scene=scene):
                sim=Simulation(render=False,scene_id=scene)
                try:
                    run_reference(sim)
                    self.assertTrue(sim.evaluator.success,sim.evaluator.snapshot())
                    checkpoint=sim.checkpoint();sim.reset();self.assertFalse(sim.evaluator.success)
                    sim.restore(checkpoint);self.assertTrue(sim.evaluator.success)
                finally:sim.close()


if __name__=='__main__':unittest.main()
