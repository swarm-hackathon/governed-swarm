"""One live writer per machine. Two processes sending orders for the same company can duplicate them.

The lock is an OS file lock, so it is released automatically if the process dies. It does not stop a
writer on another machine; the team rule (one named writer, announced in chat) covers that.
"""
import fcntl
from swarm.state import RUNS

_held = []


def acquire(who):
    """Take the writer lock or exit with a clear message naming the current holder."""
    RUNS.mkdir(exist_ok=True)
    f = open(RUNS / "writer.lock", "a+")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.seek(0)
        raise SystemExit("another live writer holds runs/writer.lock (%s); stop it first" % (f.read().strip() or "unknown"))
    f.seek(0)
    f.truncate()
    f.write(who)
    f.flush()
    _held.append(f)
    return f
