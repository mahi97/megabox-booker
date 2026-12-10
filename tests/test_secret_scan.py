"""scripts/secret_scan.py catches planted fakes and passes on the repo itself."""
import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("secret_scan", ROOT / "scripts" / "secret_scan.py")
S = importlib.util.module_from_spec(spec)
spec.loader.exec_module(S)


def kinds(text):
    return {w for _, w in S.content_problems(text)}


def test_paths():
    assert S.path_problems("state/auth.json")
    assert S.path_problems("foo/state/japay_pin")
    assert S.path_problems("config.toml") and not S.path_problems("config.example.toml")
    assert S.path_problems("screenshot.png") and not S.path_problems("docs/images/gui-01-setup-empty.png")
    assert S.path_problems("booker.log")


def test_content_catches_fakes():
    assert "Pushover key" in kinds('{"token": "aq1w2e3r4t5y6u7i8o9p0a1s2d3f4g"}')  # secret-scan: ignore
    assert "6-digit PIN" in kinds("japay_pin = 482915")                              # secret-scan: ignore
    assert not kinds("pin 123456 is the documented example")
    assert "ntfy access token" in kinds("tk_abcdefghijklmnopqrstuvwxyz012")         # secret-scan: ignore
    assert any(k.startswith("email") for k in kinds("mail me: a.person@gmail.com"))  # secret-scan: ignore
    assert not kinds("noreply@anthropic.com and 1+x@users.noreply.github.com, a@example.com")
    assert kinds("/home/alice/project") and not kinds("/home/you/project or ~/project")  # secret-scan: ignore
    assert kinds('{"cookies": [{"name": "x"}]}')                                     # secret-scan: ignore
    assert not kinds("x = 1  # secret-scan: ignore  ghp_ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghij")


def test_repo_is_clean():
    assert S.scan(S.git_files(untracked=False)) == []
