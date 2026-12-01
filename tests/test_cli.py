"""End-to-end checks of the command line, the way GitHub Actions runs it.
Uses --demo prices, so it needs no internet."""
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def run(*args, cwd):
    return subprocess.run([sys.executable, os.path.join(ROOT, "run.py"), *args], cwd=cwd,
                          capture_output=True, text=True, timeout=600)


def test_every_command_runs(tmp_path):
    for f in os.listdir(ROOT):                      # run from a scratch copy so docs/ etc. stay clean
        src = os.path.join(ROOT, f)
        if f.endswith(".py") or f in ("site", "universe_history.csv"):
            dst = tmp_path / f
            if os.path.isdir(src):
                import shutil
                shutil.copytree(src, dst)
            else:
                dst.write_bytes(open(src, "rb").read())
    cmds = [
        ("daily", "--demo", "--start", "2024-11-01"),           # live run with an early start date
        ("daily", "--demo"),                                    # second run: nothing new
        ("letter", "--month", "2024-11"),
        ("site",),
        ("backtest", "--demo", "--start", "2024-01-02", "--end", "2024-06-28", "--db", "bt.db"),
        ("compare", "--demo", "--start", "2024-01-02", "--end", "2024-06-28", "--out", "research/c.md"),
    ]
    for c in cmds:
        r = run(*c, cwd=tmp_path)
        assert r.returncode == 0, f"{' '.join(c)} failed:\n{r.stdout}\n{r.stderr}"
    assert (tmp_path / "docs" / "index.html").exists()
    assert (tmp_path / "docs" / "letters" / "2024-11.html").exists()
    assert "Multi-strategy" in (tmp_path / "research" / "c.md").read_text()
