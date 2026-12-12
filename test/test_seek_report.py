from reccy.checks import Outcome

from slyde.probe import seek_report


def test_missing_frame_and_late_frame_are_distinct() -> None:
    assert seek_report({'first': 600_000, 'second': 1_399_999}).ok
    report = seek_report({'first': 800_000})
    assert [(r.key, r.outcome) for r in report.failures] == [
        ('first', Outcome.failed),
        ('second', Outcome.unknown),
    ]
