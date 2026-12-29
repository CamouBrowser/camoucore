"""A time limit on a network call that covers looking its server's name up."""

import threading
from concurrent.futures import Future
from typing import Callable, TypeVar

T = TypeVar('T')


def within(seconds: float, call: Callable[[], T]) -> T:
    """
    What `call` returns or raises, or TimeoutError after `seconds`.

    The timeout of `requests` and `urllib` starts once a name is resolved, and
    a resolver that never answers holds getaddrinfo() for 20 seconds or more per
    name. Nothing interrupts it, so the call runs on a daemon thread, which is
    left behind.
    """
    answer: 'Future[T]' = Future()

    def run() -> None:
        try:
            answer.set_result(call())
        except BaseException as error:
            answer.set_exception(error)

    threading.Thread(target=run, daemon=True).start()
    try:
        return answer.result(timeout=seconds)
    except TimeoutError:
        if answer.done():
            raise  # the call's own
        raise TimeoutError(f'no answer within {seconds:.0f} s') from None
