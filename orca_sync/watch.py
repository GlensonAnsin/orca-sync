import time

from . import status
from .lock import acquire_singleton
from .sessions.run import sessions_sync
from .sync import sync_once


def _loop(paths, interval, config_every, with_config, iterations, sleep, log, notifier=None) -> None:
    last_config = 0.0
    last_error = {"config": None, "sessions": None}

    def failed(section: str, label: str, e: Exception) -> None:
        message = str(e)
        if last_error[section] != message:      # log a repeating error once, not every tick
            log(f"{label} failed: {message}")
            last_error[section] = message
        status.record_error(paths, section, message)

    def recovered(section: str, label: str) -> None:
        if last_error[section] is not None:
            log(f"{label} recovered")
            last_error[section] = None

    n = 0
    while iterations is None or n < iterations:
        if with_config and time.time() - last_config >= config_every:
            try:
                rep = sync_once(paths)
                recovered("config", "config sync")
                if rep.pushed or rep.pulled:
                    log(f"config: pushed {len(rep.pushed)}, pulled {len(rep.pulled)}")
            except Exception as e:  # keep the loop alive on network/git errors
                failed("config", "config sync", e)
            last_config = time.time()
        try:
            exp, imp = sessions_sync(paths)
            recovered("sessions", "session sync")
            changed = len(exp.exported) + len(imp.created) + len(imp.extended) + len(imp.forked)
            if changed:
                log(f"sessions: exported {len(exp.exported)}, created {len(imp.created)}, "
                    f"extended {len(imp.extended)}, forked {len(imp.forked)}")
        except Exception as e:
            failed("sessions", "session sync", e)
        if notifier is not None:
            try:
                notifier(paths)
            except Exception as e:
                log(f"notification check failed: {e}")
        n += 1
        if iterations is None or n < iterations:
            sleep(interval)


def run_watch(paths, interval=30, config_every=600, with_config=True, iterations=None,
              sleep=time.sleep, log=print, lock_path=None, notifier=None) -> None:
    if lock_path is None:
        _loop(paths, interval, config_every, with_config, iterations, sleep, log, notifier)
        return
    with acquire_singleton(lock_path):
        _loop(paths, interval, config_every, with_config, iterations, sleep, log, notifier)
