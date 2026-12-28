"""Bounded parallelism. Nothing here ever holds more than a small window of work in memory."""
import itertools
import multiprocessing
import random
import threading
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait


def pmap(fn, items, workers: int, stop=None):
    """Run fn over items on `workers` threads and yield results as they finish (any order).

    Items are pulled lazily in the caller's thread, at most two per worker ahead, so a generator
    over millions of rows stays a generator. After `stop` is set nothing new starts; what already
    runs is finished and yielded.
    """
    items = iter(items)
    with ThreadPoolExecutor(max_workers=max(1, workers)) as ex:
        running, more = set(), True
        try:
            while True:
                while more and len(running) < workers * 2 and not (stop and stop.is_set()):
                    try:
                        running.add(ex.submit(fn, next(items)))
                    except StopIteration:
                        more = False
                if stop and stop.is_set():
                    running = {f for f in running if not f.cancel()}
                if not running:
                    return
                done, running = wait(running, return_when=FIRST_COMPLETED)
                for f in done:
                    yield f.result()
        finally:
            for f in running:
                f.cancel()


def pmap_chunks(fn, items, workers: int, stop=None, chunk: int = 16):
    """pmap for quick work: hands items over in small groups, which costs far less than one by one."""
    items = iter(items)
    groups = iter(lambda: list(itertools.islice(items, chunk)), [])

    def run(group):
        return [fn(x) for x in group if not (stop and stop.is_set())]

    for results in pmap(run, groups, workers, stop):
        yield from results


class Throttle:
    """A concurrency limit that halves when a service says it is busy and climbs back as calls succeed."""

    def __init__(self, limit: int):
        self.max = max(1, limit)
        self.limit = float(self.max)
        self.active = 0
        self.cond = threading.Condition()

    def __enter__(self):
        with self.cond:
            while self.active >= int(self.limit):
                self.cond.wait()
            self.active += 1

    def __exit__(self, *_):
        with self.cond:
            self.active -= 1
            self.cond.notify_all()

    def busy(self):
        with self.cond:
            self.limit = max(1.0, self.limit / 2)

    def ok(self):
        with self.cond:
            self.limit = min(float(self.max), self.limit + 1 / self.limit)
            self.cond.notify_all()


def retry(call, throttle: Throttle, stop=None, tries: int = 8):
    """Call until it succeeds. Errors carry `.busy` (wait and try again) and maybe `.wait` in seconds.
    Waiting happens outside the throttle, so a sleeping call never holds a slot."""
    for attempt in range(tries):
        try:
            with throttle:
                result = call()
            throttle.ok()
            return result
        except Exception as ex:
            if not getattr(ex, "busy", False) or attempt == tries - 1 or (stop and stop.is_set()):
                raise
            throttle.busy()
            delay = getattr(ex, "wait", None)
            delay = min(120, delay if delay is not None else min(60, 2 ** attempt) + random.random())
            if stop:
                stop.wait(delay)
            else:
                threading.Event().wait(delay)


# ---- worker processes ---------------------------------------------------
def _serve(conn, fn):
    while True:
        try:
            args = conn.recv()
        except (EOFError, KeyboardInterrupt):
            return
        if args is None:
            return
        conn.send(fn(*args))


class ProcessWorkers:
    """Runs fn in child processes: real CPU parallelism, a time limit, and a damaged file that crashes or
    hangs its parser takes down one child, not the run. Each calling thread owns one child."""

    RECYCLE = 1000      # restart a child after this many files, so leaks in parsers stay bounded

    def __init__(self, fn, timeout: float):
        self.fn, self.timeout = fn, timeout
        self.ctx = multiprocessing.get_context("spawn")
        self.local, self.lock, self.children = threading.local(), threading.Lock(), set()

    def _start(self):
        ours, theirs = self.ctx.Pipe()
        p = self.ctx.Process(target=_serve, args=(theirs, self.fn), daemon=True)
        p.start()
        theirs.close()
        self.local.child, self.local.used = (p, ours), 0
        with self.lock:
            self.children.add((p, ours))

    def _kill(self, child):
        p, conn = child
        conn.close()
        p.kill()
        p.join(5)
        with self.lock:
            self.children.discard(child)

    def call(self, *args, on_timeout, on_crash, stop=None):
        """fn(*args) in this thread's child. None when `stop` was set while waiting."""
        child = getattr(self.local, "child", None)
        if child is None or self.local.used >= self.RECYCLE:
            if child:
                self._kill(child)
            self._start()
            child = self.local.child
        self.local.used += 1
        # the first file also pays for the child's start-up
        deadline = time.monotonic() + self.timeout + (60 if self.local.used == 1 else 0)
        result = on_timeout
        try:
            child[1].send(args)
            while time.monotonic() < deadline:
                if child[1].poll(0.5):
                    return child[1].recv()
                if stop and stop.is_set():
                    result = None
                    break
        except (EOFError, OSError):
            result = on_crash
        self._kill(child)
        self.local.child = None
        return result

    def close(self):
        for child in list(self.children):
            self._kill(child)
