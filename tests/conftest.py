import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

_played = []


def fork_demo():
    """The demo's Monday morning, played once per test process and copied from there."""
    from ticketpilot.platform.store import Store
    from ticketpilot.service import demo_review, demo_rig
    if not _played:
        _played.append(demo_review())
    clock = [_played[0].s.clock()]
    store = Store(clock=lambda: clock[0])
    _played[0].s.db.backup(store.db)
    return demo_rig(store, clock)
