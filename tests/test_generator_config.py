"""Land cover and the generator take their settings from pipeline.toml (whatever its values)."""
import pytest

import landcover
import Staticdrivergenerator
from pipeline_config import load

CFG = load()


def test_unknown_domain_rejected():
    with pytest.raises(SystemExit, match="Unknown domain.*parnet.*Configured: " + ", ".join(CFG["domains"])):
        Staticdrivergenerator.main(["parnet"])


def test_landcover_constants_from_config():
    t = CFG["trees"]
    assert landcover.BOX == CFG["area"]["box"]
    code, s = next(iter(t["shapes"].items()))
    assert landcover.TREE_SHAPE[code] == (s["shape"], s["crown_diameter_ratio"], s["crown_base_ratio"], s["lai"])
    assert landcover.UNMAPPED == CFG["landcover"]["unmapped_code"]
    assert landcover.OSM_TREE == dict(height=t["osm_tree_height"], kind=t["osm_tree_kind"])


def test_generator_domains_from_config():
    assert Staticdrivergenerator.DOMAINS["parent"]["x0"] == CFG["domains"]["parent"]["x0"]
