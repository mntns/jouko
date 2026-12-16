"""Supervise a Linux solver process and collect its resource use with wait4()."""

import json
import os
from pathlib import Path
import signal
import subprocess
import tempfile
import threading
import time

from .solvers import kissat_output, clasp_output

_HELPER_DIRECTORY = None
BUILD_OPTIONS = ('-O2', '-Wall', '-Wextra')
MEMORY_MEASUREMENT = 'Linux wait4 ru_maxrss; solver-process lifetime peak RSS'
MEMORY_LIMIT_ENFORCEMENT = 'sampled solver-process RSS; approximate, not a kernel ceiling'


def build_helper(directory):
    destination = Path(directory) / 'replay-exec'
    subprocess.run(['cc', *BUILD_OPTIONS, str(Path(__file__).with_name('replay_exec.c')),
                    '-o', str(destination)], check=True, capture_output=True)
    return str(destination.resolve())


def default_helper():
    global _HELPER_DIRECTORY
    if _HELPER_DIRECTORY is None:
        _HELPER_DIRECTORY = tempfile.TemporaryDirectory(prefix='jouko-replay-', dir='/tmp/opencode' if Path('/tmp/opencode').is_dir() else None)
        build_helper(_HELPER_DIRECTORY.name)
    return str(Path(_HELPER_DIRECTORY.name) / 'replay-exec')


def rss_bytes(pid):
    try:
        fields = Path(f'/proc/{pid}/statm').read_text().split()
        return int(fields[1]) * os.sysconf('SC_PAGE_SIZE')
    except (OSError, ValueError, IndexError):
        return None


def execute_solver(command, artifact, config):
    """Measure launch-to-exit time and kernel-reported peak resident memory.

    A native helper starts the solver and collects its exit status with wait4.
    Using a small helper keeps Python's pre-exec memory use out of the solver peak.
    A separate wait4 collects the helper's exit status; its usage is not reported.
    Solvers must stay single-process; one solver thread is configured externally.
    """
    artifact = Path(artifact)
    artifact.mkdir()
    helper = config.get('helper') or default_helper()
    usage_file, pid_file = artifact / 'kernel_usage.json', artifact / 'solver.pid'
    helper_command = [helper, str(usage_file), str(pid_file), *command]
    (artifact / 'command.json').write_text(json.dumps(command, indent=2) + '\n')
    result = dict(outcome='error', phase='launch', limit_phase=None,
                  solver_process_peak_rss_bytes=None, sampled_peak_rss_bytes=0,
                  rss_samples=0)
    with (artifact / 'solver.stdout').open('wb') as output, (artifact / 'solver.stderr').open('wb') as errors:
        start = time.monotonic()
        try:
            pid = os.posix_spawn(helper, helper_command,
                                 dict(os.environ, OMP_NUM_THREADS='1', OPENBLAS_NUM_THREADS='1'), setsid=True,
                                 file_actions=[(os.POSIX_SPAWN_DUP2, output.fileno(), 1),
                                               (os.POSIX_SPAWN_DUP2, errors.fileno(), 2)])
        except OSError as error:
            result.update(error=f'{type(error).__name__}: {error}', wall_seconds=time.monotonic() - start)
            return result
        result.update(helper_pid=pid, phase='solver_process')
        forced = None
        completed = threading.Event()
        reaped = {}

        def reap():
            try:
                _, status, usage = os.wait4(pid, 0)
                reaped.update(status=status, usage=usage, end=time.monotonic())
            except BaseException as error:
                reaped['error'] = error
            finally:
                completed.set()

        reaper = threading.Thread(target=reap, name='solver-wait4')
        reaper.start()
        previous_sample, max_gap = None, None
        solver_pid = None

        def kill_solver():
            if solver_pid:
                try:
                    os.killpg(solver_pid, signal.SIGKILL)
                except ProcessLookupError:
                    try:
                        os.kill(solver_pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass

        try:
            while not completed.is_set():
                if solver_pid is None and pid_file.exists():
                    try:
                        solver_pid = int(pid_file.read_text().strip())
                        result['pid'] = solver_pid
                    except ValueError:
                        pass
                now = time.monotonic()
                if previous_sample is not None:
                    max_gap = max(max_gap or 0, now - previous_sample)
                previous_sample = now
                rss = rss_bytes(solver_pid) if solver_pid else None
                if rss is not None:
                    result['rss_samples'] += 1
                    result['sampled_peak_rss_bytes'] = max(result['sampled_peak_rss_bytes'], rss)
                if forced is None:
                    if rss is not None and rss > config['memory_mib'] * 1024**2:
                        forced = 'memory_limit'
                    elif now - start >= config['wall_seconds']:
                        forced = 'timeout'
                    if forced:
                        kill_solver()
                elif solver_pid:
                    kill_solver()
                completed.wait(config['sample_seconds'])
        except BaseException:
            if solver_pid is None and pid_file.exists():
                try:
                    solver_pid = int(pid_file.read_text().strip())
                except ValueError:
                    pass
            kill_solver()
            reaper.join()
            raise
        reaper.join()
        if 'error' in reaped:
            raise reaped['error']
        if solver_pid is None and pid_file.exists():
            solver_pid = int(pid_file.read_text().strip())
            result['pid'] = solver_pid
        if not usage_file.exists():
            result.update(outcome='error', error='native helper failed to record solver usage', wall_seconds=reaped['end'] - start)
            return result
        kernel = json.loads(usage_file.read_text())
        returncode = os.waitstatus_to_exitcode(kernel['status'])
        end = kernel['end']
        # No solver descendants are expected; kill any leftover group members.
        try:
            if solver_pid:
                os.killpg(solver_pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    elapsed = end - start
    if elapsed >= config['wall_seconds']:
        forced = forced or 'timeout'
    result.update(returncode=returncode,
                  termination_signal=-returncode if returncode < 0 else None,
                  wall_seconds=elapsed, user_cpu_seconds=kernel['user_cpu_seconds'], system_cpu_seconds=kernel['system_cpu_seconds'],
                  solver_process_peak_rss_bytes=int(kernel['maxrss_kib'] * 1024),
                  max_observed_sample_gap_seconds=max_gap,
                  # Direct child resource use is valid only for these non-forking solvers.
                  phase='complete' if not forced else 'solver_process')
    if forced:
        result.update(outcome=forced, limit_phase='solver_process')
    elif returncode in (126, 127):
        result.update(outcome='error', error=f'solver exec failed (exit {returncode})')
    else:
        result['outcome'] = 'pending_decision_parse'
    return result


def parse_solver_result(result, backend, artifact):
    """A signal/invalid exit is an error, never an UNSAT or inferred OOM."""
    if result['outcome'] != 'pending_decision_parse':
        return result
    text = (Path(artifact) / 'solver.stdout').read_text(errors='replace')
    try:
        if backend == 'kissat_replay':
            outcome, search, _ = kissat_output(text, result['returncode'])
        elif backend == 'clasp_replay':
            outcome, search, _ = clasp_output(text, result['returncode'])
        else:
            raise ValueError(f'unknown replay backend: {backend}')
        result.update(outcome=outcome, search=search)
    except (ValueError, TypeError, KeyError) as error:
        result.update(outcome='error', error=str(error))
    return result
