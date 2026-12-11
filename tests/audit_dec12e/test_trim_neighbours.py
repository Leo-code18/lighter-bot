"""The halted-branch trim (console-4) after the check of 12 Dec audit 3 (ops-1, ops-2, ops-3): neighbours that must
hold. The failing cases themselves are in test_ops_trim.py."""
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "audit_dec12d"))

import test_ops_trim as T                                         # noqa: E402


def test_the_trim_module_still_has_its_three_cases():
    names = [n for n in dir(T) if n.startswith("test_ops_trim")]
    assert len(names) >= 3, names


def test_resume_forgets_the_trim_back_off(tmp_path):
    from dn_fixtures import Clock, build_pair, make_cfg
    ctl, *_ = build_pair(tmp_path, Clock(), make_cfg(tmp_path))
    ctl._trim_wait["BTC"] = (0.0013, 3, 1e18)
    asyncio.run(ctl.resume()) if asyncio.iscoroutinefunction(ctl.resume) else ctl.resume()
    assert ctl._trim_wait == {}
