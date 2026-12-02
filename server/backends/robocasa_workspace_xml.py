"""Keep RoboCasa's short-lived generated object XML off shared guest assets."""
from contextlib import contextmanager
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import xml.etree.ElementTree as ET


@contextmanager
def workspace_object_xml():
    """Scope the installed SDK's object factory adapter to one worker reset.

    MJCFObject has no output-directory option: it writes a generated XML beside
    its input. Give it only a private input XML, retaining all upstream parsing,
    scaling and physics. No SDK files or shared assets are changed.
    """
    if os.environ.get('TIERACT_WORKSPACE') != '1':
        yield
        return

    from robocasa.utils import env_utils
    from robosuite.models.base import MujocoXML

    original = env_utils.MJCFObject
    private = Path.home()/'.cache/embodiworks/robocasa365/generated-xml'

    class WorkspaceMJCFObject(original):
        def __init__(self, name, mjcf_path, *args, **kwargs):
            source = os.fspath(mjcf_path)
            self._source_xml_folder = os.path.dirname(source)
            private.mkdir(parents=True, exist_ok=True, mode=0o700)
            # Per-object lifetime also removes the SDK's intermediate file if
            # construction fails before its own os.remove call.
            with TemporaryDirectory(prefix='object-', dir=private) as folder:
                staged = Path(folder)/'model.xml'
                staged.write_bytes(Path(source).read_bytes())
                super().__init__(name, str(staged), *args, **kwargs)
            # Model XML and metadata must not retain random temporary paths:
            # reset fingerprints and checkpoint asset references stay stable.
            self.mjcf_path = source
            self.folder = self._source_xml_folder
            self.file = source

        def postprocess_model_xml(self, xml_str):
            root = ET.fromstring(super().postprocess_model_xml(xml_str))
            # Run the SAME SDK resolution against the ORIGINAL folder before
            # its constructor resolves the private generated XML. This keeps
            # relative mesh/texture (and other asset file) targets unchanged,
            # including the upstream robosuite path fixup performed above.
            MujocoXML.resolve_asset_dependency(SimpleNamespace(
                folder=self._source_xml_folder, asset=root.find('asset')))
            # Avoid upstream's nonstandard encoding='utf8' declaration: Expat
            # rejects it when the now-absolute asset path contains non-ASCII.
            return ET.tostring(root, encoding='unicode')

    # Kitchen.create_obj uses this single binding. The backend owns one kitchen
    # per isolated worker; do not replace the SDK class globally or patch I/O.
    env_utils.MJCFObject = WorkspaceMJCFObject
    try:
        yield
    finally:
        env_utils.MJCFObject = original
