"""MuJoCo 4 runs in its own interpreter; the 3.x workbench stays reproducible."""
import mujoco
from ..simulation import Simulation, MODELS
from ..scenes import SCENES, TASKS


class MuJoCo4Simulation(Simulation):
    def __init__(self, *args, **kwargs):
        if mujoco.__version__ != '4.0.1':
            raise ValueError('此适配器要求独立的 MuJoCo 4.0.1 运行环境。')
        super().__init__(*args, **kwargs)

    def load(self, *args, **kwargs):
        result = super().load(*args, **kwargs)
        self.model.opt.enableflags |= int(mujoco.mjtEnableBit.mjENBL_SPECULATIVE)
        return result

    @staticmethod
    def backend_identity():
        from ..simulators import backend_identity
        return backend_identity('mujoco4', mujoco.__version__)

    def observe(self):
        result = super().observe()
        result['backend'] = self.backend_identity()
        return result

    def state(self):
        result = super().state()
        result['engine'] = 'MuJoCo 4'
        result['physics_features'] = {'speculative_contacts': True}
        return result

    def validate_record_backend(self, record):
        saved = record.get('backend') or {}
        current = self.backend_identity()
        if any(saved.get(key) != current[key] for key in ('engine_id', 'engine_version', 'state_schema')):
            raise ValueError('记录的引擎或版本不一致，请切换到生成该记录的环境。')
