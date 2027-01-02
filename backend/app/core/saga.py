"""Work of several steps in different places: if one step fails, the finished ones are undone, last one first.

    with saga.steps() as undo:
        create_file();  undo(delete_file)
        create_user();  undo(delete_user)
        send_mail()     # fails: the user and the file go again

Steps inside one database need none of this, there one transaction does it.
"""

import logging
from contextlib import contextmanager

log = logging.getLogger("voiceflow.saga")


@contextmanager
def steps():
    done = []
    try:
        yield done.append
    except BaseException:
        for undo in reversed(done):
            try:
                undo()
            except Exception:  # noqa: BLE001 - the others still have to be undone
                log.exception("a step could not be undone")
        raise
