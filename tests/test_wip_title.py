"""Title-based WIP matcher — pure unit tests for
``matches_wip_title``, the precision-first heuristic that decides whether a post
title explicitly declares work-in-progress. No DB, no network.

Precision matters more than recall here: a false positive applies the ``wip``
system tag, which HIDES a finished post from the Explore browse — so the
negative cases (substrings like ``swipe`` / ``wiped``) are the load-bearing ones.
"""
import pytest

from backend.app.services.wip_title import matches_wip_title


@pytest.mark.parametrize("title", [
    "WIP",
    "wip",
    "WiP",
    "Harbor Heroines - WIP Part 1", # the shape the gate was built for
    "sketch (WIP)",
    "[WIP] new piece",
    "WIP: colour test",
    "cool art WIP2",                # trailing digit = "WIP part 2", still WIP
    "W.I.P.",
    "W.I.P",
    "work in progress",
    "Work In Progress",
    "commission work-in-progress",
    "big_project_work_in_progress",
    "final touches, wip",
])
def test_matches_positive(title):
    assert matches_wip_title(title) is True


@pytest.mark.parametrize("title", [
    None,
    "",
    "a quick swipe left",           # 'wip' inside swipe — must NOT match
    "she wiped the counter",        # wiped
    "wiping down the desk",         # wiping
    "unwiped surface",
    "progressive rock cover",       # 'progress' inside progressive, no 'work in'
    "workin on it",                 # not the full phrase
    "finished at last",
    "Kawips diner",                 # 'wip' mid-word
    "swipright",
    "quick sketch of Juno",         # soft cue — NOT a HARD WIP match
])
def test_matches_negative(title):
    assert matches_wip_title(title) is False
