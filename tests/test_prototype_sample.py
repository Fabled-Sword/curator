"""A character's reference draw (`stable_sample`): which of its reference regions
become prototypes when there are more than the cap. The draw must not depend on
the order the database returns rows, and must move by one region when one
reference is added or removed, or every refresh can redraw the set and the next
retraction pass removes auto tags the previous auto-apply added."""
import random

from backend.app.services.ml.character_prototypes import stable_sample

SALT = "1317:42:figure"


def _items(ids):
    return [(i, f"vec{i}") for i in ids]


def _ids(items):
    return {i for i, _ in items}


def test_rows_in_any_order_give_the_same_draw():
    items = _items(range(1, 2001))
    first = _ids(stable_sample(items, 64, SALT))
    for seed in range(5):
        shuffled = items[:]
        random.Random(seed).shuffle(shuffled)
        assert _ids(stable_sample(shuffled, 64, SALT)) == first


def test_one_more_reference_changes_at_most_one_prototype():
    items = _items(range(1, 2001))
    before = _ids(stable_sample(items, 64, SALT))
    for extra in range(2001, 2101):
        after = _ids(stable_sample([*items, (extra, "new")], 64, SALT))
        assert len(after) == 64
        assert len(before - after) <= 1


def test_one_reference_fewer_changes_at_most_one_prototype():
    items = _items(range(1, 2001))
    before = _ids(stable_sample(items, 64, SALT))
    for gone in range(1, 101):
        after = _ids(stable_sample([x for x in items if x[0] != gone], 64, SALT))
        assert len(after) == 64
        assert len(before - after) <= 1


def test_each_character_and_group_draws_its_own_sample():
    items = _items(range(1, 2001))
    figure = _ids(stable_sample(items, 64, "1317:42:figure"))
    head = _ids(stable_sample(items, 64, "1317:42:head"))
    assert figure != head


def test_a_set_within_the_cap_is_kept_whole():
    items = _items(range(1, 11))
    assert stable_sample(items, 64, SALT) == items
    assert stable_sample(items, 0, SALT) == items


def test_the_draw_keeps_each_region_with_its_vector():
    items = _items(range(1, 501))
    for rid, vec in stable_sample(items, 64, SALT):
        assert vec == f"vec{rid}"
