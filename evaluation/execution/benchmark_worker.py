"""Run one Jouko pipeline and record its phases, timings, and solver-input sizes."""

import json
from pathlib import Path
import subprocess
import sys
import time

# The supervisor executes this file directly; tests import it as a package.
if __package__:
    from . import solvers
else:
    import solvers


def cnf_counts(path):
    header = None
    clauses = literals = pending = 0
    used = set()
    with open(path) as stream:
        for line in stream:
            line = line.strip()
            if not line or line.startswith('c'):
                continue
            if line.startswith('p'):
                _, kind, nv, nc = line.split()
                if kind != 'cnf' or header is not None:
                    raise ValueError('invalid DIMACS header')
                header = int(nv), int(nc)
                continue
            if header is None:
                raise ValueError('missing DIMACS header')
            for token in line.split():
                literal = int(token)
                if literal:
                    used.add(abs(literal))
                    literals += 1
                    pending += 1
                else:
                    clauses += 1
                    pending = 0
    if header is None or min(header) < 0 or clauses != header[1] or pending or max(used, default=0) > header[0]:
        raise ValueError('DIMACS counts do not match header')
    return dict(variables=header[0], occurring_variables=len(used), clauses=clauses,
                literal_occurrences=literals, cnf_bytes=Path(path).stat().st_size)


class GroundObserver:
    """Forwarding observer; text ASPIF describes gringo output before clasp preprocessing."""

    def __init__(self, path):
        self.stream = open(path, 'wb')
        self.step_ended = False
        self.atoms = set()
        self.counts = dict(facts=0, normal_rules=0, choice_rules=0, constraints=0,
                           weight_rules=0, head_literal_occurrences=0,
                           body_literal_occurrences=0, aggregate_elements=0)

    def write(self, *parts):
        self.stream.write((' '.join(map(str, parts)) + '\n').encode())

    def ids(self, values):
        self.atoms.update(abs(x) for x in values if x)

    def init_program(self, incremental):
        self.write('asp', 1, 0, 0, 'incremental' if incremental else '')

    def begin_step(self):
        self.step_ended = False

    def end_step(self):
        # clingo can delay this notification until solve(); finish() serializes
        # the terminator of this single grounded step before invoking solve.
        if self.stream.closed or self.step_ended:
            return
        self.write(0)
        self.step_ended = True
        self.stream.flush()

    def rule(self, choice, head, body):
        self.ids(head)
        self.ids(body)
        kind = 'constraints' if not head else 'choice_rules' if choice else 'facts' if not body else 'normal_rules'
        self.counts[kind] += 1
        self.counts['head_literal_occurrences'] += len(head)
        self.counts['body_literal_occurrences'] += len(body)
        self.write(1, int(choice), len(head), *head, 0, len(body), *body)

    def weight_rule(self, choice, head, lower_bound, body):
        self.ids(head)
        self.ids([lit for lit, _ in body])
        self.counts['weight_rules'] += 1
        self.counts['head_literal_occurrences'] += len(head)
        self.counts['aggregate_elements'] += len(body)
        self.write(1, int(choice), len(head), *head, 1, lower_bound, len(body),
                   *(x for pair in body for x in pair))

    def minimize(self, priority, literals):
        self.ids([lit for lit, _ in literals])
        self.write(2, priority, len(literals), *(x for pair in literals for x in pair))

    def project(self, atoms):
        self.ids(atoms)
        self.write(3, len(atoms), *atoms)

    def output_atom(self, symbol, atom):
        self.ids([atom])
        text = str(symbol)
        self.write(4, len(text.encode()), text, int(bool(atom)), *([atom] if atom else []))

    def output_term(self, symbol, condition):
        self.ids(condition)
        text = str(symbol)
        self.write(4, len(text.encode()), text, len(condition), *condition)

    def external(self, atom, value):
        self.ids([atom])
        self.write(5, atom, value.value)

    def assume(self, literals):
        self.ids(literals)
        self.write(6, len(literals), *literals)

    def heuristic(self, atom, type_, bias, priority, condition):
        self.ids([atom, *condition])
        self.write(7, atom, type_.value, bias, priority, len(condition), *condition)

    def acyc_edge(self, node_u, node_v, condition):
        self.ids(condition)
        self.write(8, node_u, node_v, len(condition), *condition)

    def __getattr__(self, name):
        if name.startswith('theory_'):
            def unsupported(*args):
                raise ValueError('theory directives are unsupported by this benchmark observer')
            return unsupported
        raise AttributeError(name)

    def finish(self):
        self.end_step()
        self.stream.close()
        return dict(self.counts, ground_atoms=len(self.atoms),
                    ground_representation_bytes=Path(self.stream.name).stat().st_size)


def run(request, emit):
    artifact = Path(request['artifact'])
    backend = request['backend']
    if backend not in ('sat', 'asp'):
        raise ValueError('v3 runs Jouko encodings only; reference JSON is not solver input')
    timings = {}
    emit(representation_complete=False)

    def timed(name, operation):
        emit(phase=name)
        start = time.monotonic()
        value = operation()
        timings[name] = time.monotonic() - start
        emit(timings=dict(timings))
        return value

    source = artifact / ('encoding.cnf' if backend == 'sat' else 'encoding.lp')
    pipeline_start = time.monotonic()
    command = [request['jouko'], 'compile', 'dimacs' if backend == 'sat' else 'asp',
               request['formula'], request['instance'], '--semantics', request['semantics'],
               '--constancy', request['constancy']]

    def compile_program():
        with source.open('wb') as output, (artifact / 'compiler.stderr').open('wb') as errors:
            subprocess.run(command, stdout=output, stderr=errors, check=True)
    timed('encoding_seconds', compile_program)
    if backend == 'sat':
        emit(representation_complete=True)

    if backend == 'sat':
        representation = timed('representation_count_seconds', lambda: cnf_counts(source))
        emit(representation=representation)
        command = solvers.kissat_command(request['kissat'], source, request['solver_seed'])
        emit(phase='solver_call_seconds')
        start = time.monotonic()
        decision = None
        with (artifact / 'solver.stdout').open('wb') as log, (artifact / 'solver.stderr').open('wb') as errors:
            process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=errors)
            with process.stdout:
                for line in process.stdout:
                    log.write(line)
                    decision = solvers.kissat_decision(line)
                    if decision is not None:
                        now = time.monotonic()
                        emit(outcome=decision, decision_monotonic=now,
                             pipeline_seconds=now - pipeline_start, solver_decision_seconds=now - start)
            code = process.wait()
        timings['solver_call_seconds'] = time.monotonic() - start
        _, diagnostics, _ = solvers.kissat_output((artifact / 'solver.stdout').read_text(), code)
        emit(timings=timings, search=diagnostics, returncode=code)
    else:
        def prepare():
            import clingo
            control = clingo.Control(solvers.clingo_options(request['solver_seed']))
            observer = GroundObserver(artifact / 'ground.aspif')
            control.register_observer(observer, replace=False)
            control.load(str(source))
            return control, observer
        control, observer = timed('loading_preparation_seconds', prepare)
        timed('grounding_seconds', lambda: control.ground([('base', [])]))

        def finalize_representation():
            representation = observer.finish()
            representation.update(non_ground_source_bytes=source.stat().st_size,
                                  symbolic_atoms=len(control.symbolic_atoms))
            return representation
        emit(representation=timed('ground_representation_seconds', finalize_representation))
        emit(representation_complete=True, phase='solver_call_seconds')
        start = time.monotonic()
        result = control.solve()
        now = time.monotonic()
        timings['solver_call_seconds'] = now - start
        outcome = 'sat' if result.satisfiable else 'unsat' if result.unsatisfiable else 'error'
        emit(outcome=outcome, decision_monotonic=now, pipeline_seconds=now - pipeline_start,
             timings=timings)
        stats = control.statistics
        emit(search=solvers.clingo_api_search(stats))
    emit(phase='complete')


def main():
    request = json.loads(Path(sys.argv[1]).read_text())
    with open(Path(request['artifact']) / 'events.jsonl', 'a', buffering=1) as events:
        def emit(**fields):
            events.write(json.dumps(dict(monotonic=time.monotonic(), **fields)) + '\n')
        try:
            run(request, emit)
        except BaseException as error:
            emit(outcome='error', error=f'{type(error).__name__}: {error}')
            raise


if __name__ == '__main__':
    main()
