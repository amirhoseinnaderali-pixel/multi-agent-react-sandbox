import os
import selectors
import shutil
import signal
import subprocess
import tempfile
import time
import uuid
from pathlib import Path

from config import (
    CPU_LIMIT,
    DOCKER_IMAGE,
    MAX_OUTPUT_BYTES,
    MEMORY_LIMIT,
    PROCESS_LIMIT,
    TIMEOUT,
)


def _result():
    return {
        "exit_code": None,
        "stdout": "",
        "stderr": "",
        "runtime": 0.0,
        "timed_out": False,
        "output_limited": False,
        "infrastructure_error": False,
        "error": "",
    }


def check_docker():
    if shutil.which("docker") is None:
        return {"available": False, "error": "Docker CLI is not installed."}
    try:
        daemon = subprocess.run(
            ["docker", "info", "--format", "{{.ServerVersion}}"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        return {"available": False, "error": f"Docker daemon check failed: {error}"}
    if daemon.returncode != 0:
        return {"available": False, "error": "Docker daemon is unavailable."}

    try:
        image = subprocess.run(
            ["docker", "image", "inspect", DOCKER_IMAGE],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        return {"available": False, "error": f"Docker image check failed: {error}"}
    if image.returncode != 0:
        return {
            "available": False,
            "error": f"Docker image {DOCKER_IMAGE} is not available locally.",
        }
    return {"available": True, "error": ""}


def _stop_container(process, name):
    try:
        subprocess.run(
            ["docker", "rm", "-f", name],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        pass
    if process.poll() is None:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        try:
            process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


def run_program(code, input_text="", timeout=TIMEOUT):
    result = _result()
    started = time.monotonic()
    name = f"vmar-ps-{uuid.uuid4().hex[:12]}"

    if shutil.which("docker") is None:
        result["infrastructure_error"] = True
        result["error"] = "Docker CLI is not installed."
        return result

    process = None
    overflow = False
    timed_out = False
    output = {"stdout": bytearray(), "stderr": bytearray()}

    with tempfile.TemporaryDirectory(prefix="vmar_ps_") as work_dir:
        os.chmod(work_dir, 0o755)
        code_path = Path(work_dir, "solution.py")
        code_path.write_text(code, encoding="utf-8")
        os.chmod(code_path, 0o644)
        command = [
            "docker", "run", "--rm", "--pull=never", "--name", name, "-i",
            "--network=none", "--user=65534:65534",
            f"--cpus={CPU_LIMIT}", f"--memory={MEMORY_LIMIT}m",
            f"--memory-swap={MEMORY_LIMIT}m", f"--pids-limit={PROCESS_LIMIT}",
            "--read-only", "--cap-drop=ALL",
            "--security-opt=no-new-privileges:true",
            "--tmpfs", "/tmp:rw,noexec,nosuid,nodev,size=16m",
            "--mount", f"type=bind,source={work_dir},target=/work,readonly",
            "--workdir=/work", "--entrypoint=python", DOCKER_IMAGE,
            "-I", "-B", "/work/solution.py",
        ]
        try:
            process = subprocess.Popen(
                command,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                start_new_session=True,
                bufsize=0,
            )
        except OSError as error:
            result["infrastructure_error"] = True
            result["error"] = f"Could not start Docker: {error}"
            result["runtime"] = round(time.monotonic() - started, 4)
            return result

        selector = selectors.DefaultSelector()
        deadline = started + timeout
        stream_error = ""
        stream_finished = False
        try:
            for label, stream in (("stdout", process.stdout), ("stderr", process.stderr)):
                os.set_blocking(stream.fileno(), False)
                selector.register(stream, selectors.EVENT_READ, label)

            input_bytes = input_text.encode("utf-8")
            input_offset = 0
            if input_bytes:
                os.set_blocking(process.stdin.fileno(), False)
                selector.register(process.stdin, selectors.EVENT_WRITE, "stdin")
            else:
                process.stdin.close()

            while selector.get_map() or process.poll() is None:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    timed_out = True
                    break
                if not selector.get_map():
                    time.sleep(min(remaining, 0.02))
                    continue
                for key, _ in selector.select(min(remaining, 0.1)):
                    if key.data == "stdin":
                        try:
                            written = os.write(
                                key.fileobj.fileno(), input_bytes[input_offset:input_offset + 4096]
                            )
                            input_offset += written
                        except BrokenPipeError:
                            input_offset = len(input_bytes)
                        if input_offset >= len(input_bytes):
                            selector.unregister(key.fileobj)
                            key.fileobj.close()
                        continue

                    try:
                        chunk = os.read(key.fileobj.fileno(), 4096)
                    except BlockingIOError:
                        continue
                    if not chunk:
                        selector.unregister(key.fileobj)
                        key.fileobj.close()
                        continue
                    remaining_bytes = MAX_OUTPUT_BYTES - sum(map(len, output.values()))
                    output[key.data].extend(chunk[:max(0, remaining_bytes)])
                    if len(chunk) > remaining_bytes:
                        overflow = True
                        break
                if overflow:
                    break
            stream_finished = True
        except (OSError, ValueError) as error:
            stream_error = f"Docker stream failed: {error}"
        finally:
            selector.close()
            if not stream_finished:
                _stop_container(process, name)

        if timed_out or overflow:
            _stop_container(process, name)
        elif not stream_error:
            try:
                process.wait(timeout=max(0.1, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                timed_out = True
                _stop_container(process, name)

        try:
            subprocess.run(
                ["docker", "rm", "-f", name],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            pass

        for stream in (process.stdin, process.stdout, process.stderr):
            if stream and not stream.closed:
                stream.close()

        result["exit_code"] = process.returncode
        result["stdout"] = output["stdout"].decode("utf-8", errors="replace")
        result["stderr"] = output["stderr"].decode("utf-8", errors="replace")
        result["timed_out"] = timed_out
        result["output_limited"] = overflow
        result["runtime"] = round(time.monotonic() - started, 4)
        if stream_error:
            result["infrastructure_error"] = True
            result["error"] = stream_error
        elif timed_out:
            result["error"] = "Execution timed out."
        elif overflow:
            result["error"] = f"Output exceeded {MAX_OUTPUT_BYTES} bytes."
        elif process.returncode in (125, 126, 127):
            result["infrastructure_error"] = True
            result["error"] = result["stderr"].strip() or "Docker could not start the container."
        else:
            result["error"] = result["stderr"].strip()
    return result
