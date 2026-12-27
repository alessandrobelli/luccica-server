"""Run from the repository root with:  python -m unittest discover tests

"Turn off the PC when this book finishes" (power_off.py). The shutdown command is always a stand-in here:
nothing in these tests can turn a computer off."""

import subprocess
import tempfile
import unittest
from pathlib import Path

from raccontami_sync import power_off
from raccontami_sync.jsonfile import read_json, write_json


class Job:
    def __init__(self, state="running", on=False, on_fail=False):
        self.id, self.state = "job", state
        self.power_off, self.power_off_on_fail = on, on_fail
        self.saved = []  # the flags at each save

    def save(self):
        self.saved.append(power_off.to_status(self))


class Command:
    """Stands in for subprocess.run."""

    def __init__(self, code=0, error=None):
        self.calls, self.code, self.error = [], code, error

    def __call__(self, argv, **_):
        self.calls.append(argv)
        if self.error:
            raise self.error
        return subprocess.CompletedProcess(argv, self.code, "", "")


class Timer:
    """Stands in for threading.Timer: the test says when the time is up."""

    def __init__(self, seconds, then):
        self.seconds, self.then, self.started, self.cancelled = seconds, then, False, False

    def start(self):
        self.started = True

    def cancel(self):
        self.cancelled = True


class Case(unittest.TestCase):
    def setUp(self):
        self.run_command, self.now, self.timers = Command(), 0.0, []
        self.switch = power_off.Switch(run=self.run_command, clock=lambda: self.now, log=lambda _: None,
                                       timer=lambda *a: self.timers.append(Timer(*a)) or self.timers[-1])

    def time_is_up(self):
        for t in self.timers:
            if t.started and not t.cancelled:
                t.then()

    def turned_off(self, *jobs):
        self.switch.check(list(jobs))
        self.time_is_up()
        return bool(self.run_command.calls)


class WhenTest(Case):
    def test_a_finished_book_turns_the_computer_off(self):
        self.assertTrue(self.turned_off(Job("done", on=True)))

    def test_a_book_not_chosen_does_not(self):
        self.assertFalse(self.turned_off(Job("done")))

    def test_a_book_still_running_does_not(self):
        self.assertFalse(self.turned_off(Job("running", on=True)))

    def test_it_waits_while_another_job_runs(self):
        self.assertFalse(self.turned_off(Job("done", on=True), Job("running")))

    def test_it_waits_while_another_job_is_queued(self):
        self.assertFalse(self.turned_off(Job("done", on=True), Job("queued")))

    def test_a_job_on_hold_is_not_waited_for(self):
        self.assertTrue(self.turned_off(Job("done", on=True), Job("held")))

    def test_it_turns_off_once_the_other_work_has_ended_even_in_failure(self):
        chosen, other = Job("done", on=True), Job("running")
        self.switch.check([chosen, other])
        other.state = "failed"
        self.assertTrue(self.turned_off(chosen, other))


class CancelledTest(Case):
    def test_a_failed_book_does_not_turn_the_computer_off(self):
        self.assertFalse(self.turned_off(Job("failed", on=True)))

    def test_a_failed_book_loses_the_choice_and_that_is_saved(self):
        job = Job("failed", on=True)
        self.switch.check([job])
        self.assertEqual([{}], job.saved)

    def test_a_failed_book_turns_it_off_when_asked_to_in_case_of_failure_too(self):
        self.assertTrue(self.turned_off(Job("failed", on=True, on_fail=True)))

    def test_a_held_book_does_not(self):
        self.assertFalse(self.turned_off(Job("held", on=True)))

    def test_a_held_book_does_not_even_in_case_of_failure_too(self):
        self.assertFalse(self.turned_off(Job("held", on=True, on_fail=True)))

    def test_a_deleted_book_is_no_longer_there_to_turn_it_off(self):
        chosen = Job("running", on=True, on_fail=True)
        self.switch.check([chosen])
        self.assertFalse(self.turned_off(Job("done")))


class ChooseTest(Case):
    def test_in_case_of_failure_needs_the_first_choice(self):
        job = Job("queued")
        self.switch.choose(job, False, True)
        self.assertFalse(job.power_off_on_fail)

    def test_a_waiting_book_can_be_chosen(self):
        job = Job("queued")
        self.switch.choose(job, True, False)
        self.assertTrue(job.power_off)

    def test_a_book_that_has_ended_cannot_be_chosen(self):
        self.assertIsNotNone(self.switch.choose(Job("done"), True, False))

    def test_a_held_book_cannot_be_chosen(self):
        self.assertIsNotNone(self.switch.choose(Job("held"), True, False))

    def test_a_finished_book_that_is_waiting_can_be_unticked(self):
        job = Job("done", on=True)
        self.switch.choose(job, False, False)
        self.assertFalse(job.power_off)


class CommandTest(Case):
    def test_the_server_waits_60_seconds_itself(self):
        self.switch.check([Job("done", on=True)])
        self.assertEqual(60, self.timers[0].seconds)

    def test_nothing_is_asked_of_windows_while_it_waits(self):
        self.switch.check([Job("done", on=True)])
        self.assertEqual([], self.run_command.calls)

    def test_the_command_has_no_time_so_windows_does_not_force_programs_to_close(self):
        self.turned_off(Job("done", on=True))
        self.assertEqual([["shutdown", "/s", "/t", "0"]], self.run_command.calls)

    def test_the_choice_is_forgotten_before_the_wait(self):  # so the next start does not turn it off again
        job = Job("done", on=True)
        self.switch.check([job])
        self.assertEqual([{}], job.saved)

    def test_it_is_asked_only_once(self):
        job = Job("done", on=True)
        self.switch.check([job])
        self.switch.check([job])
        self.time_is_up()
        self.assertEqual(1, len(self.run_command.calls))

    def test_a_second_chosen_book_does_not_start_a_second_wait(self):
        self.switch.check([Job("done", on=True)])
        self.switch.check([Job("done", on=True)])
        self.assertEqual(1, len(self.timers))

    def test_it_is_pending_for_the_60_seconds(self):
        self.switch.check([Job("done", on=True)])
        self.now = 59
        self.assertTrue(self.switch.pending())

    def test_it_is_no_longer_pending_once_the_time_is_up(self):
        self.turned_off(Job("done", on=True))
        self.assertFalse(self.switch.pending())

    def test_a_command_that_cannot_start_does_not_stop_the_timer_thread(self):
        self.run_command.error = OSError("no such program")
        self.turned_off(Job("done", on=True))
        self.assertFalse(self.switch.pending())

    def test_cancel_keeps_the_computer_on(self):
        self.switch.check([Job("done", on=True)])
        self.switch.cancel()
        self.time_is_up()
        self.assertEqual([], self.run_command.calls)

    def test_cancel_at_the_last_moment_keeps_the_computer_on(self):  # the timer had already fired
        self.switch.check([Job("done", on=True)])
        self.switch.cancel()
        self.timers[0].then()
        self.assertEqual([], self.run_command.calls)

    def test_cancel_ends_the_waiting(self):
        self.switch.check([Job("done", on=True)])
        self.switch.cancel()
        self.assertFalse(self.switch.pending())

    def test_cancel_with_nothing_to_cancel_says_so(self):
        self.assertFalse(self.switch.cancel())


class RestartTest(Case):
    def reload(self, state, on=True, on_fail=False):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "status.json"
            write_json(path, {"state": state, **power_off.to_status(Job(state, on, on_fail))})
            job = Job(state)
            power_off.from_status(job, read_json(path))
        return job

    def test_the_choice_survives_a_restart(self):
        self.assertTrue(self.reload("queued").power_off)

    def test_the_failure_choice_survives_a_restart(self):
        self.assertTrue(self.reload("queued", on_fail=True).power_off_on_fail)

    def test_nothing_is_written_for_a_job_without_the_choice(self):
        self.assertEqual({}, power_off.to_status(Job()))

    def test_a_status_from_before_has_no_choice(self):
        job = Job()
        power_off.from_status(job, {"state": "queued"})
        self.assertFalse(job.power_off)

    def test_a_start_never_turns_the_computer_off(self):
        self.switch.at_start([self.reload("done")])
        self.assertEqual([], self.run_command.calls)

    def test_a_start_with_nothing_left_to_do_forgets_a_finished_book(self):
        job = self.reload("done")
        self.switch.at_start([job])
        self.assertFalse(job.power_off)

    def test_a_start_with_work_to_do_keeps_waiting(self):
        job = self.reload("done")
        self.switch.at_start([job, Job("queued")])
        self.assertTrue(job.power_off)

    def test_a_job_put_on_hold_at_the_start_loses_the_choice(self):
        job = self.reload("held")
        self.switch.at_start([job])
        self.assertFalse(job.power_off)


class WindowsOnlyTest(unittest.TestCase):
    def test_on_windows_it_is_offered(self):
        self.assertTrue(power_off.available("win32"))

    def test_elsewhere_it_is_not(self):
        self.assertFalse(power_off.available("linux"))


if __name__ == "__main__":
    unittest.main()
