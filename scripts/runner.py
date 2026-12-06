"""Runs many tasks in parallel with: live progress, a time limit per task, and a Ctrl+C that always works
(including on Windows, where a plain ThreadPoolExecutor ignores Ctrl+C until every thread finishes)."""
import os, sys, time, signal, threading
from common import STOP


class TaskTimeout(Exception):
    pass


def run_all(items, fn, *, workers=8, label=lambda x: str(x), on_result=None, task_timeout=180, on_stop=None):
    """fn(item) -> result. on_result(item, result, error) is called in the main thread as each finishes.
    Each task runs in its own thread, and its clock starts when it really starts running (not while it waits).
    A task still running after task_timeout seconds is reported as timed out and abandoned: its thread no longer
    counts toward `workers`, so one stuck site can never hold up the companies after it."""
    import queue
    total = len(items)
    done = 0
    pending_items = list(items)
    results = queue.Queue()
    live = {}            # token -> (item, started)
    abandoned = [0]
    stopping = {"flag": False}

    def _sigint(signum, frame):
        if stopping["flag"]:            # second Ctrl+C: leave immediately
            os._exit(130)
        stopping["flag"] = True
        STOP.set()
        print("\n⏹  Stopping… saving what's done so far (press Ctrl+C again to quit instantly)", flush=True)

    def _run(token, it):
        try:
            results.put((token, fn(it), None))
        except BaseException as e:      # noqa: keep going whatever one company does
            results.put((token, None, e))

    try:
        old = signal.signal(signal.SIGINT, _sigint)
    except ValueError:                  # not in the main thread (tests)
        old = None
    t0 = time.monotonic()
    stop_at = t0
    seq = 0
    try:
        while pending_items or live:
            while pending_items and len(live) < workers and not STOP.is_set():
                it = pending_items.pop(0)
                seq += 1
                live[seq] = (it, time.monotonic())
                threading.Thread(target=_run, args=(seq, it), daemon=True, name=f"jr-{seq}").start()
            if STOP.is_set() and not live:
                break
            try:
                token, res, err = results.get(timeout=0.5)     # short waits keep Ctrl+C responsive
            except queue.Empty:
                token = None
            if token is not None and token in live:
                it, _ = live.pop(token)
                done += 1
                if on_result:
                    on_result(it, res, err)
            now = time.monotonic()
            for tok, (it, started) in list(live.items()):
                if now - started > task_timeout:
                    live.pop(tok)
                    done += 1
                    abandoned[0] += 1
                    if on_result:
                        on_result(it, None, TaskTimeout(f"took longer than {task_timeout}s"))
                    print(f"[{done}/{total}] ⏱  {label(it)}: timed out after {task_timeout}s (skipped, moving on)", flush=True)
            if STOP.is_set():
                # give running tasks a moment to notice STOP, then leave
                if not live or time.monotonic() - stop_at > 5:
                    break
            else:
                stop_at = time.monotonic()
        if STOP.is_set() and on_stop:
            on_stop()
    finally:
        if old is not None:
            signal.signal(signal.SIGINT, old)
    return {"done": done, "total": total, "secs": round(time.monotonic() - t0, 1), "stopped": STOP.is_set(),
            "abandoned": abandoned[0]}


def hard_exit(code=0):
    """Leave without waiting for abandoned threads (stuck sockets, browser workers)."""
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(code)
