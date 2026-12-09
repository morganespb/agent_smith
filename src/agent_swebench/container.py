import subprocess
import time
import uuid

EVAL_SCRIPT_PATH = "/eval.sh"  # must match EVAL_SCRIPT in mcp_tools_swebench.py
START_TIMEOUT_SECONDS = 60


def full_image_name(image: str) -> str:
    """'swebench/x:latest' -> 'docker.io/swebench/x:latest'. Podman (42 machines) refuses
    names without a registry when it has no terminal to ask which registry to use."""
    first = image.split("/")[0]
    if "/" in image and ("." in first or ":" in first or first == "localhost"):
        return image  # already has a registry
    return f"docker.io/{image}" if "/" in image else f"docker.io/library/{image}"


def docker(*args: str, stdin: str = "") -> str:
    """Runs a docker command on the host: returns stdout, raises on failure."""
    process = subprocess.run(["docker", *args], input=stdin, capture_output=True, text=True)
    if process.returncode != 0:
        raise RuntimeError(f"docker {args[0]} failed: {process.stderr.strip()}")
    return process.stdout.strip()


class Container:
    """The task's container, removed even if the agent is killed with kill -9.

    Its main process is `cat`, reading the stdin of a `docker run -i` that this
    process holds. When we exit, or die, that stdin closes, `cat` ends, the
    container stops and `--rm` removes it. `remove()` does it at once on a normal exit.
    """

    def __init__(self, image: str) -> None:
        self.image = full_image_name(image)
        self.name = f"agent-smith-{uuid.uuid4().hex[:12]}"
        self._run: subprocess.Popen | None = None

    def start(self) -> str:
        present = subprocess.run(["docker", "image", "inspect", self.image], capture_output=True)
        if present.returncode != 0:
            docker("pull", self.image)  # an error here is clearer than one from `docker run`
        self._run = subprocess.Popen(
            ["docker", "run", "-i", "--rm", "--name", self.name, self.image,
             "sh", "-c", "cat > /dev/null"],
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            start_new_session=True,  # Ctrl-C in the terminal must not reach `docker run`
        )
        deadline = time.monotonic() + START_TIMEOUT_SECONDS
        while time.monotonic() < deadline:
            if self._run.poll() is not None:
                error = self._run.stderr.read().decode(errors="replace") if self._run.stderr else ""
                raise RuntimeError(f"docker run failed: {error.strip()}")
            running = subprocess.run(
                ["docker", "inspect", "-f", "{{.State.Running}}", self.name],
                capture_output=True, text=True,
            )
            if running.stdout.strip() == "true":
                return self.name
            time.sleep(0.2)
        self.remove()
        raise RuntimeError(f"container of {self.image} did not start in time")

    def copy_eval_script(self, script: str) -> None:
        docker("exec", "-i", self.name, "bash", "-c", f"cat > {EVAL_SCRIPT_PATH}", stdin=script)

    def install_linter(self) -> None:
        """Best effort: pyflakes lets edit_file report lint warnings. Failure is ignored."""
        # same python as edit_file's checks (PYTHON in mcp_tools_swebench.py)
        command = "$(command -v python || command -v python3) -m pip install -q pyflakes"
        try:
            subprocess.run(
                ["docker", "exec", self.name, "bash", "-c", command],
                capture_output=True, timeout=120,
            )
        except subprocess.TimeoutExpired:
            pass

    def remove(self) -> None:
        """Never raises: it runs in `finally`, it must not hide the agent's result."""
        subprocess.run(["docker", "rm", "-f", self.name], capture_output=True)
        if self._run is not None:
            if self._run.stdin:
                self._run.stdin.close()
            try:
                self._run.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self._run.kill()
            self._run = None
