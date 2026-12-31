"""Source the real zshrc with a private home and fake SSH tools."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import socket
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


class SSHStartup(unittest.TestCase):
    def setUp(self):
        # Keep AF_UNIX paths below macOS's 104-byte limit.
        tmp = tempfile.TemporaryDirectory(dir="/tmp")
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.sock = self.home / ".ssh/agent.sock"
        self.sock.parent.mkdir()
        (self.home / "bin").mkdir()
        for name in ("ssh-agent", "ssh-add", "ssh", "security"):
            stub = self.home / "bin" / name
            stub.write_text("""#!/bin/sh
echo "${0##*/} $*" >> "$HOME/calls"
case "${0##*/} $*" in
  "ssh-add -l")
    [ -f "$HOME/ready" ] && [ -S "$SSH_AUTH_SOCK" ] && exit "$PROBE"
    exit 2 ;;
  "ssh-agent -a $HOME/.ssh/agent.sock")
    sleep 0.2
    python3 -c 'import socket, os; socket.socket(socket.AF_UNIX).bind(os.environ["SSH_AUTH_SOCK"])' || exit 1
    touch "$HOME/ready" ;;
  "ssh example")
    [ -e "$SSH_AUTH_SOCK" ] || exit 1
    echo "manual:$SSH_ASKPASS_REQUIRE" ;;
  *) exit 99 ;;
esac
""")
            stub.chmod(0o700)

    def shell(self, index, probe=1):
        zdot = self.home / str(index)
        zdot.mkdir()
        result = subprocess.run(
            ["zsh", "-fc", 'source ./.zshrc; print -r -- "$SSH_AUTH_SOCK"; ssh example'],
            cwd=ROOT, timeout=15, capture_output=True, text=True,
            env={"HOME": str(self.home), "ZDOTDIR": str(zdot), "TERM": "dumb",
                 "PATH": f"{self.home}/bin:/usr/bin:/bin", "PROBE": str(probe),
                 "SSH_ASKPASS_REQUIRE": "prefer"},
            stdin=subprocess.DEVNULL,
        )
        self.assertEqual(result.stdout.splitlines()[-2:], [str(self.sock), "manual:prefer"],
                         result.stderr)

    def test_parallel_stale_socket_then_empty_and_loaded_agent(self):
        with socket.socket(socket.AF_UNIX) as stale:
            stale.bind(str(self.sock))
        with ThreadPoolExecutor(6) as pool:
            list(pool.map(self.shell, range(6)))
        self.assertTrue(self.sock.is_socket())
        self.shell(6, probe=0)
        self.assertCountEqual((self.home / "calls").read_text().splitlines(),
                              ["ssh-agent -a " + str(self.sock)] +
                              ["ssh-add -l", "ssh example"] * 7)

    def test_unexpected_file_survives_unreachable_agent(self):
        self.sock.write_text("keep")
        self.shell(0)
        self.assertEqual(self.sock.read_text(), "keep")
        self.assertEqual((self.home / "calls").read_text().splitlines(),
                         ["ssh-add -l", "ssh example"])
