"""
Process-wide lock for changes to the eligible training data (issue #37).

The prediction model is trained on the records in ``network_tests``. To
publish a freshly trained model, ``final_predictor`` must be sure that
the data it trained on is still the data in the database, with no record
inserted or deleted between that check and the swap.

Every code path that inserts into or deletes from ``network_tests`` holds
``history_write_lock`` around its write *and commit*. ``final_predictor``
holds the same lock while it re-reads the data, compares the version and
publishes the model. A write therefore commits either before the check
(and the candidate is discarded as outdated) or after publication (and
the model is reported as stale on the next check); it can never commit
inside that window. The lock is *not* held while a model trains, so
saving records is not blocked by training.

It is an in-process lock. Records written by another process are not
covered. Those are still detected: the data version is re-read from the
database on every prediction request and status check.

The lock is stored on ``sys`` so that modules imported both as
``backend.x`` and as plain ``x`` (as this project does) still share one
lock.
"""

import sys
import threading

_REGISTRY_NAME = "_smart_connectivity_history_write_lock"

history_write_lock = getattr(sys, _REGISTRY_NAME, None)
if history_write_lock is None:
    history_write_lock = threading.RLock()
    setattr(sys, _REGISTRY_NAME, history_write_lock)
