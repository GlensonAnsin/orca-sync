import time

from . import status
from .lock import acquire_singleton
from .sessions.run import sessions_sync
from .sync import sync_once


def _loop(paths, interval, config_every, with_config, iterations, sleep, log) -> None:
    last_config = 0.0
    n = 0
    while iterations is None or n < iterations:
        if with_config and time.time() - last_config >= config_every:
            try:
                rep = sync_once(paths)
                if rep.pushed or rep.pulled:
                    log(f"config: pushed {len(rep.pushed)}, pulled {len(rep.pulled)}")
            except Exception as e:  # keep the loop alive on network/git errors
                log(f"config sync failed: {e}")
                status.record_error(paths, "config", str(e))
            last_config = time.time()
        try:
            exp, imp = sessions_sync(paths)
            changed = len(exp.exported) + len(imp.created) + len(imp.extended) + len(imp.forked)
            if changed:
                log(f"sessions: exported {len(exp.exported)}, created {len(imp.created)}, "
                    f"extended {len(imp.extended)}, forked {len(imp.forked)}")
        except Exception as e:
            log(f"session sync failed: {e}")
            status.record_error(paths, "sessions", str(e))
        n += 1
        if iterations is None or n < iterations:
            sleep(interval)


def run_watch(paths, interval=30, config_every=600, with_config=True, iterations=None,
              sleep=time.sleep, log=print, lock_path=None) -> None:
    if lock_path is None:
        _loop(paths, interval, config_every, with_config, iterations, sleep, log)
        return
    with acquire_singleton(lock_path):
        _loop(paths, interval, config_every, with_config, iterations, sleep, log)
