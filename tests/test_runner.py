from __future__ import annotations

import os
import sys
import time
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from behaves_like.model import Case, FileChange, FileState, Observation, RunConfig
from behaves_like.runner import SCRATCH_TOKEN, canonical_root, resolve_command, run_case
from conftest import GENEROUS

PY = sys.executable


def run_py(code: str, case: Case | None = None, config: RunConfig | None = None) -> Observation:
    case = case or Case()
    full = Case(args=("-c", code, *case.args), stdin=case.stdin, files=case.files)
    return run_case([PY], full, config or RunConfig(timeout=GENEROUS, max_output=20_000))


def test_observes_stdout_stderr_exit_and_stdin() -> None:
    obs = run_py(
        "import sys; d=sys.stdin.read(); print(d.upper(), end=''); print('warn', file=sys.stderr);"
        " sys.exit(3)",
        Case(stdin=b"abc\n"),
    )
    assert (obs.status, obs.stdout, obs.stderr) == ("exit:3", b"ABC\n", b"warn\n")


def test_observes_created_modified_and_deleted_files_with_modes() -> None:
    code = (
        "import os; open('new.txt','w').write('n'); os.chmod('new.txt', 0o600);"
        " open('keep.txt','a').write('+'); os.remove('gone.txt'); os.mkdir('d')"
    )
    case = Case(files=(("keep.txt", b"k"), ("gone.txt", b"g"), ("same.txt", b"s")))
    changes = {c.path: c for c in run_py(code, case).files}
    assert set(changes) == {"new.txt", "keep.txt", "gone.txt", "d"}
    assert changes["new.txt"] == FileChange("new.txt", "created", FileState("file", 0o600, b"n"))
    assert changes["keep.txt"].change == "modified"
    assert changes["keep.txt"].state == FileState("file", 0o644, b"k+")
    assert changes["gone.txt"] == FileChange("gone.txt", "deleted")
    assert changes["d"].state is not None and changes["d"].state.kind == "dir"


def test_looping_program_is_stopped_at_the_time_limit() -> None:
    # No stopwatch: the program never ends by itself, so a run that returns was stopped,
    # and the status says by what.
    obs = run_py("while True: pass", config=RunConfig(timeout=0.5))
    assert obs.status == "timeout" and obs.exit_code is None


def test_runaway_output_is_capped_and_the_run_stopped() -> None:
    # The time limit is one that no machine needs to print five lines, so the status
    # shows that the cap ended the run, however slowly the program started.
    obs = run_py("while True: print('y' * 1000)", config=RunConfig(timeout=600.0, max_output=5000))
    assert obs.status == "output-limit" and len(obs.stdout) == 5000 and obs.stdout_truncated


def _alive(pid: int) -> bool:
    """Whether ``pid`` is still running (a killed but not yet reaped process is not)."""
    try:
        with open(f"/proc/{pid}/stat") as handle:
            return handle.read().rsplit(")", 1)[1].split()[0] != "Z"
    except FileNotFoundError:
        pass
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return os.path.exists("/proc/self/stat") is False


def test_leftover_child_processes_are_killed() -> None:
    obs = run_case(["sh"], Case(args=("-c", "sleep 30 & echo $!")), RunConfig(timeout=3.0))
    assert obs.status == "exit:0"
    child = int(obs.stdout.strip())
    # The child was sent a kill signal before the run returned and is gone as soon as it is
    # scheduled again.  The wait ends when it is gone, so its length costs nothing; it is
    # still shorter than the 30 seconds the child would live if it had not been killed.
    deadline = time.monotonic() + 20.0
    while _alive(child) and time.monotonic() < deadline:
        time.sleep(0.02)
    assert not _alive(child), "background child survived the run"


def test_program_reading_from_the_terminal_does_not_hang() -> None:
    # A program that waited for the terminal would end with the status "timeout"; the
    # limit is long so that a slow start of the interpreter cannot look like that.
    code = "open('/dev/tty').readline()"
    obs = run_py(code, config=RunConfig(timeout=60.0))
    assert obs.status == "exit:1" and b"Error" in obs.stderr  # no controlling terminal


def test_binary_and_non_utf8_output_is_kept_byte_for_byte() -> None:
    obs = run_py("import sys; sys.stdout.buffer.write(bytes(range(256)))")
    assert obs.stdout == bytes(range(256))
    assert Observation.from_json(obs.to_json()).stdout == obs.stdout


def test_missing_program_is_an_observation_not_a_crash() -> None:
    obs = run_case("definitely-not-a-program-xyz", Case())
    assert obs.status == "exit:127" and b"cannot execute" in obs.stderr


def test_environment_is_fixed_and_scratch_is_removed() -> None:
    os.environ["BEHAVES_LIKE_LEAK"] = "1"
    try:
        obs = run_py(
            "import os; print(sorted(os.environ)); print(os.getcwd())",
            config=RunConfig(env=(("EXTRA", "1"),)),
        )
    finally:
        del os.environ["BEHAVES_LIKE_LEAK"]
    names, cwd = obs.stdout.decode().splitlines()
    assert "BEHAVES_LIKE_LEAK" not in names and "'EXTRA'" in names and "'TZ'" in names
    assert cwd == obs.root + "/work" and not os.path.exists(obs.root)


def test_writes_outside_the_scratch_directory_are_flagged() -> None:
    code = "import os; open(os.path.join(os.environ['HOME'], 'note.txt'), 'w').write('x')"
    obs = run_py(code)
    assert obs.escapes == ("~/note.txt",) and obs.files == ()


LISTING = "import os; print(sorted(os.listdir('.')))"


@pytest.mark.parametrize(
    "files",
    [
        (("a", b"x"), ("a/b", b"y")),  # one name as a file and as a directory
        (("n" * 300, b"x"),),  # longer than a file name may be
        ((".", b"x"),),
        (("dir/", b"x"),),
        (("../up.txt", b"x"),),
        (("/absolute.txt", b"x"),),
    ],
)
def test_an_input_file_that_cannot_be_created_is_left_out(
    files: tuple[tuple[str, bytes], ...],
) -> None:
    obs = run_py(LISTING, Case(files=(*files, ("ok.txt", b"1"))))
    assert obs.status == "exit:0" and b"'ok.txt'" in obs.stdout and obs.files == ()
    assert not os.path.exists("/absolute.txt")


@settings(max_examples=40, deadline=None)
@given(
    st.dictionaries(
        st.text(alphabet="ab/.\x00é", max_size=6) | st.text(max_size=300),
        st.binary(max_size=8),
        max_size=4,
    )
)
def test_any_input_file_names_give_an_observation(files: dict[str, bytes]) -> None:
    obs = run_py("print('ran')", Case(files=tuple(files.items())))
    assert (obs.status, obs.stdout) == ("exit:0", b"ran\n")


def test_scratch_path_is_canonicalized_for_storage() -> None:
    obs = run_py("import os; print(os.getcwd()); open('p.txt','w').write(os.getcwd())")
    canon = canonical_root(obs)
    assert canon.stdout == f"{SCRATCH_TOKEN}/work\n".encode()
    assert canon.files[0].state is not None
    assert canon.files[0].state.content == f"{SCRATCH_TOKEN}/work".encode()
    assert canonical_root(canon) == canon


def test_relative_program_paths_are_resolved(tmp_path: Path) -> None:
    (tmp_path / "tool.py").write_text("print('hi')\n")
    resolved = resolve_command(f"{PY} tool.py --flag", cwd=str(tmp_path))
    assert resolved == (PY, str(tmp_path / "tool.py"), "--flag")


@given(
    st.lists(st.text(st.characters(blacklist_categories=["Cs"]), max_size=8), max_size=4),
    st.binary(max_size=64),
    st.dictionaries(st.text("abc.", min_size=1, max_size=5), st.binary(max_size=32), max_size=3),
)
def test_case_round_trips_through_json(
    args: list[str], stdin: bytes, files: dict[str, bytes]
) -> None:
    case = Case(tuple(args), stdin, tuple(files.items()))
    again = Case.from_json(case.to_json())
    assert again == case and again.key() == case.key()
