from quant_platform.workflow import component_source_inventory
from quant_platform.util import stable_hash

def test_hash_tracks_code_not_local_runtime(tmp_path):
    code=tmp_path/"engine.py";code.write_text("version=1")
    old=stable_hash(component_source_inventory(tmp_path))
    (tmp_path/".venv").mkdir();(tmp_path/".venv"/"runtime").write_text("ignore")
    (tmp_path/"data").mkdir();(tmp_path/"data"/"private.csv").write_text("ignore")
    assert stable_hash(component_source_inventory(tmp_path))==old
    code.write_text("version=2")
    assert stable_hash(component_source_inventory(tmp_path))!=old
