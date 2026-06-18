"""
Layer 1 tests: pure logic, NO Docker required. Run anywhere.

    python test_logic.py

These guard against the scariest regression: an edit silently dropping a
security flag from the docker command. If this passes, the lockdown command
is still assembled correctly.
"""

import sandbox_runner as sr


def test_all_security_flags_present() -> None:
    cmd = sr._build_docker_command("sbx-test")
    required = [
        "--network", "none",
        "--read-only",
        "--cap-drop", "ALL",
        "--user", "1000:1000",
        "--security-opt", "no-new-privileges",
        "--memory=128m",
        "--memory-swap=128m",
        "--cpus=0.5",
        "--pids-limit=64",
        "--interactive",
        "-I", "-B", "-",
    ]
    missing = [f for f in required if f not in cmd]
    assert not missing, f"MISSING SECURITY FLAGS: {missing}"
    # tmpfs flag has a composite value, check separately
    assert any("noexec" in c and "nosuid" in c for c in cmd), "tmpfs hardening missing"
    print("PASS: all security flags present")


def test_reads_from_stdin_not_argument() -> None:
    cmd = sr._build_docker_command("sbx-test")
    # The script source must be stdin ("-"), never "-c <code>" (argv leak).
    assert cmd[-1] == "-", "script should be read from stdin"
    assert "-c" not in cmd, "code must NOT be passed as a command-line argument"
    print("PASS: code is read from stdin, not argv")


def test_no_bind_mount() -> None:
    cmd = sr._build_docker_command("sbx-test")
    # After the stdin switch there must be no -v mount of user code.
    assert "-v" not in cmd, "there should be no bind mount anymore"
    print("PASS: no host bind mount present")


def test_output_truncation() -> None:
    out = sr._truncate(b"x" * 100_000)
    assert len(out) == sr.MAX_OUTPUT_BYTES, "truncation broken"
    print("PASS: output truncates to 64KB")


def test_invalid_utf8_does_not_crash() -> None:
    out = sr._truncate(b"\xff\xfe garbage \x00")
    assert isinstance(out, str), "decode must not raise on bad bytes"
    print("PASS: invalid UTF-8 handled safely")


if __name__ == "__main__":
    test_all_security_flags_present()
    test_reads_from_stdin_not_argument()
    test_no_bind_mount()
    test_output_truncation()
    test_invalid_utf8_does_not_crash()
    print("\nAll logic tests passed.")
