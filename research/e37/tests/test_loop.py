import os, pathlib, subprocess, sys

ROOT = pathlib.Path(__file__).resolve().parents[1]


def git(*a, cwd):
    return subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def setup(tmp_path, body):
    code = tmp_path / "code/research/e37"
    code.mkdir(parents=True)
    (code / "collect.py").write_text(body)
    bind = tmp_path / "bin"
    bind.mkdir()
    (bind / "python").symlink_to(sys.executable)
    remote, data = tmp_path / "remote.git", tmp_path / "data"
    git("init", "-q", "--bare", str(remote), cwd=tmp_path)
    git("init", "-q", "-b", "e37-data", str(data), cwd=tmp_path)
    git("config", "user.name", "t", cwd=data)
    git("config", "user.email", "t@example.com", cwd=data)
    git("config", "commit.gpgsign", "false", cwd=data)
    git("remote", "add", "origin", str(remote), cwd=data)
    (data / "e37").mkdir()
    return remote, data, dict(os.environ, PATH=f"{bind}{os.pathsep}{os.environ['PATH']}")


def run(tmp_path, data, env, seconds="3"):
    return subprocess.run(["bash", str(ROOT / "loop.sh"), str(tmp_path / "code"), str(data), seconds, "1"], env=env).returncode


APPEND = "import sys\nopen(sys.argv[1] + '/runs.jsonl', 'a').write('x\\n')\n"


def test_loop_publishes_each_round_and_stops(tmp_path):
    remote, data, env = setup(tmp_path, APPEND)
    assert run(tmp_path, data, env) == 0
    n = int(git("rev-list", "--count", "e37-data", cwd=remote))
    assert 2 <= n <= 3
    assert len((data / "e37/runs.jsonl").read_text().splitlines()) == n


def test_loop_survives_failed_collect(tmp_path):
    remote, data, env = setup(tmp_path, APPEND + "sys.exit(1)\n")
    assert run(tmp_path, data, env) == 0
    assert int(git("rev-list", "--count", "e37-data", cwd=remote)) >= 2


def test_loop_reports_persistent_push_failure(tmp_path):
    remote, data, env = setup(tmp_path, APPEND)
    git("remote", "set-url", "origin", str(tmp_path / "nope.git"), cwd=data)
    assert run(tmp_path, data, env, "2") == 1
