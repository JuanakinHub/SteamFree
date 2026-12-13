"""Cancelación cooperativa y progreso de una búsqueda en su hilo de trabajo."""

from concurrent.futures import CancelledError
from contextlib import contextmanager
from contextvars import ContextVar
from threading import Event

_current = ContextVar("steamfree_scan", default=None)


class ScanControl:
    def __init__(self, report):
        self.stopped = Event()
        self.report = report

    def cancel(self):
        self.stopped.set()

    @contextmanager
    def active(self):
        token = _current.set(self)
        try:
            yield
        finally:
            _current.reset(token)


def checkpoint(message=""):
    control = _current.get()
    if control:
        if control.stopped.is_set():
            raise CancelledError()
        if message:
            control.report(control, message)
